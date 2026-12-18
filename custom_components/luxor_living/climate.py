"""Climate platform for LUXORliving integration."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from homeassistant.components.climate import (
    ClimateEntity,
    ClimateEntityFeature,
    HVACMode,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ATTR_TEMPERATURE, Platform, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .coordinator import LuxorLivingCoordinator
from .knx_gateway import LuxorKNXGateway

_LOGGER = logging.getLogger(__name__)

PARALLEL_UPDATES = 1

DEFAULT_MIN_TEMP = 5.0
DEFAULT_MAX_TEMP = 35.0

# The LXP exports `minSollwert` / `maxSollwert` as the code of the ETS parameter, not as
# degrees. Same tables for H6, H6 24V, E1 and E1 S RF. Min code 0..15 = 5..20 degrees C.
_MAX_SETPOINT_BY_CODE = {
    3: 20.0,
    4: 21.0,
    5: 22.0,
    6: 23.0,
    7: 24.0,
    8: 25.0,
    10: 27.0,
    13: 30.0,
    15: 32.0,
}


def _code(parameters: Any, name: str) -> int | None:
    try:
        return int(parameters[name])
    except (KeyError, TypeError, ValueError, OverflowError):  # inf is no code
        return None


def setpoint_limits(parameters: Any) -> tuple[float, float]:
    """Return (min, max) setpoint of a heating channel from its LXP parameters.

    A missing, unknown or contradicting value falls back to the Home Assistant default
    range, so a device we do not know never gets a narrower range than before.
    """
    if not isinstance(parameters, dict):
        return DEFAULT_MIN_TEMP, DEFAULT_MAX_TEMP
    min_code = _code(parameters, "minSollwert")
    lo = 5.0 + min_code if min_code is not None and 0 <= min_code <= 15 else DEFAULT_MIN_TEMP
    hi = _MAX_SETPOINT_BY_CODE.get(_code(parameters, "maxSollwert"), DEFAULT_MAX_TEMP)
    if lo >= hi:
        return DEFAULT_MIN_TEMP, DEFAULT_MAX_TEMP
    return lo, hi


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up LUXORliving climate devices from a config entry."""
    _LOGGER.info("Setting up LUXORliving climate devices")

    state = entry.runtime_data
    coordinator = state.coordinator
    mapper = state.mapper
    knx_gateway = state.knx_gateway

    if not mapper:
        _LOGGER.warning("No mapper found, skipping climate setup")
        return

    if not coordinator:
        _LOGGER.error("No coordinator found, skipping climate setup")
        return

    # Get all climate entities from mapper
    climate_entities = mapper.get_entities_by_platform(Platform.CLIMATE)
    _LOGGER.info("Creating %d climate entities", len(climate_entities))

    # Create climate entities asynchronously
    entities = await asyncio.gather(
        *[
            _create_climate_entity(coordinator, entry, mapped_entity, knx_gateway)
            for mapped_entity in climate_entities
        ]
    )

    async_add_entities(entities)


async def _create_climate_entity(
    coordinator: LuxorLivingCoordinator,
    entry: ConfigEntry,
    mapped_entity: Any,
    knx_gateway: LuxorKNXGateway,
) -> ClimateEntity:
    """Create a climate entity asynchronously."""
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(
        None, lambda: _create_climate_entity_sync(coordinator, entry, mapped_entity, knx_gateway)
    )


def _create_climate_entity_sync(
    coordinator: LuxorLivingCoordinator,
    entry: ConfigEntry,
    mapped_entity: Any,
    knx_gateway: LuxorKNXGateway,
) -> LuxorClimate:
    """Create a climate entity synchronously."""
    return LuxorClimate(
        coordinator=coordinator,
        knx_gateway=knx_gateway,
        mapped_entity=mapped_entity,
        entry_id=entry.entry_id,
    )


# HA 2027.1 renamed the climate temperature attributes to ``native_*`` and
# deprecated the old names (they stop working in 2027.11). The new attributes do
# not exist before 2027.1, so pick the names at import time instead of requiring
# a specific HA version.
_HAS_NATIVE_TEMPERATURE = hasattr(ClimateEntity, "_attr_native_temperature_unit")


class LuxorClimate(ClimateEntity):
    """Representation of a LUXORliving climate device (H6 heating actuator)."""

    _attr_has_entity_name = True
    # Assigned as a plain class attribute further down (after the version check).
    _attr_supported_features = (
        ClimateEntityFeature.TARGET_TEMPERATURE
        | ClimateEntityFeature.TURN_OFF
        | ClimateEntityFeature.TURN_ON
    )
    _attr_target_temperature_step = 0.5
    _attr_min_temp = DEFAULT_MIN_TEMP
    _attr_max_temp = DEFAULT_MAX_TEMP

    def __init__(
        self,
        coordinator: LuxorLivingCoordinator,
        knx_gateway: LuxorKNXGateway,
        mapped_entity: Any,
        entry_id: str,
    ) -> None:
        """Initialize the climate entity."""
        self.coordinator = coordinator
        self.knx_gateway = knx_gateway
        self._entry_id = entry_id

        # Map datapoint addresses by role (MappedEntity.datapoints is already dict[str, int])
        self._datapoints = mapped_entity.datapoints

        # Track cooling capability (based on UmschaltenHeitzenKühlen datapoint presence)
        attributes = mapped_entity.attributes
        if isinstance(attributes, dict) and attributes.get("setpoint_limits_verified"):
            self._attr_min_temp, self._attr_max_temp = setpoint_limits(mapped_entity.parameters)
        self._cooling_capable = mapped_entity.cooling_capable
        self._attr_hvac_modes = (
            [HVACMode.HEAT, HVACMode.COOL, HVACMode.OFF]
            if self._cooling_capable
            else [HVACMode.HEAT, HVACMode.OFF]
        )

        # Set unique ID
        self._attr_unique_id = mapped_entity.unique_id

        # Set name
        self._attr_name = mapped_entity.name

        # Set device info
        device_id = mapped_entity.device_id
        self._attr_device_info = {
            "identifiers": {(DOMAIN, device_id)},
            "name": mapped_entity.device_name,
            "manufacturer": "Theben",
            "model": "LUXORliving",
        }

        # Initialize state
        self._current_temperature = None
        self._target_temperature = None
        self._attr_hvac_mode = HVACMode.HEAT
        self._window_contact_open = False

        # Listener refs stored for cleanup in async_will_remove_from_hass
        self._knx_listener_refs: list[tuple[int, Any]] = []

    # ── Version-independent temperature state ───────────────────────────────
    # Kept as plain attributes and published via the property names that the
    # running HA version expects, so the deprecated ``_attr_current_temperature``
    # / ``_attr_target_temperature`` writes disappear without breaking < 2027.1.

    @property
    def current_temperature(self) -> float | None:
        """Return the measured temperature."""
        return self._current_temperature

    @property
    def target_temperature(self) -> float | None:
        """Return the setpoint."""
        return self._target_temperature

    @property
    def native_current_temperature(self) -> float | None:  # pragma: no cover - HA >= 2027.1
        """Return the measured temperature (native unit variant)."""
        return self._current_temperature

    @property
    def native_target_temperature(self) -> float | None:  # pragma: no cover - HA >= 2027.1
        """Return the setpoint (native unit variant)."""
        return self._target_temperature

    @property
    def temperature_unit(self) -> str:
        """Return the unit of measurement."""
        return UnitOfTemperature.CELSIUS

    @property
    def native_temperature_unit(self) -> str:  # pragma: no cover - HA >= 2027.1
        """Return the unit of measurement (native variant)."""
        return UnitOfTemperature.CELSIUS

    @property
    def available(self) -> bool:
        """Return if entity is available."""
        return self.knx_gateway.connected

    def _raise_if_unavailable(self) -> None:
        """Raise HomeAssistantError if the gateway is not available."""
        if not self.available:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="entity_unavailable",
            )

    @property
    def _target_dp_key(self) -> str:
        """Return the preferred setpoint datapoint key.

        Priority: StatusSollwert (actuator) > status@Sollwert (RTR sensor) > Sollwert.
        """
        if "StatusSollwert" in self._datapoints:
            return "StatusSollwert"
        if "status@Sollwert" in self._datapoints:
            return "status@Sollwert"
        return "Sollwert"

    async def async_added_to_hass(self) -> None:
        """Run when entity is added to hass."""
        await super().async_added_to_hass()

        # Register KNX listeners — must run here, not in __init__, so that
        # async_write_ha_state() is safe and __init__ stays thread-safe
        # (it runs in an executor via run_in_executor).
        if "Istwert" in self._datapoints:
            addr = self._datapoints["Istwert"]
            self.knx_gateway.register_listener(addr, self._handle_temperature_update)
            self._knx_listener_refs.append((addr, self._handle_temperature_update))

        if self._target_dp_key in self._datapoints:
            addr = self._datapoints[self._target_dp_key]
            self.knx_gateway.register_listener(addr, self._handle_setpoint_update)
            self._knx_listener_refs.append((addr, self._handle_setpoint_update))

        if "WindowContact" in self._datapoints:
            addr = self._datapoints["WindowContact"]
            self.knx_gateway.register_listener(addr, self._handle_window_contact_update)
            self._knx_listener_refs.append((addr, self._handle_window_contact_update))

        if "UmschaltenHeitzenKühlen" in self._datapoints:
            addr = self._datapoints["UmschaltenHeitzenKühlen"]
            self.knx_gateway.register_listener(addr, self._handle_mode_switch_update)
            self._knx_listener_refs.append((addr, self._handle_mode_switch_update))

        # Request the initial state *without* blocking platform setup. These are
        # paced KNX group reads (0.35 s each), so awaiting them here serialised
        # every entity of the platform and pushed setup past HA's 10 s warning
        # threshold (measured against the real project). The values arrive as
        # telegrams and update the state when they land.
        if self.knx_gateway.connected:
            initial_read = self._update_temperature(is_initial=True)
            hass = getattr(self, "hass", None)
            if hass is not None:
                hass.async_create_task(
                    initial_read,
                    name=f"luxor_living initial read {self._attr_unique_id}",
                )
            else:  # not attached to a running HA (unit tests)
                await initial_read

    async def async_will_remove_from_hass(self) -> None:
        """Run when entity is removed from hass."""
        for addr, cb in self._knx_listener_refs:
            self.knx_gateway.unregister_listener(addr, cb)
        self._knx_listener_refs.clear()

    def _handle_temperature_update(self, group_address: str, value: Any) -> None:
        """Handle actual temperature update received via KNX telegram (DPT 9.001 float)."""
        if isinstance(value, (int, float)):
            self._current_temperature = float(value)
            self.async_write_ha_state()

    def _handle_setpoint_update(self, group_address: str, value: Any) -> None:
        """Handle target setpoint update received via KNX telegram (DPT 9.001 float)."""
        if isinstance(value, (int, float)):
            self._target_temperature = float(value)
            self.async_write_ha_state()

    def _handle_window_contact_update(self, group_address: str, value: Any) -> None:
        """Handle window contact update received via KNX telegram."""
        if value is not None:
            self._window_contact_open = bool(value)
            self.async_write_ha_state()

    def _handle_mode_switch_update(self, group_address: str, value: Any) -> None:
        """Handle heating/cooling mode-switch telegram received via KNX.

        UmschaltenHeitzenKühlen is a shared GA — one physical switch drives all
        H6 devices on the bus at once, so every H6 entity must listen for it,
        not just the one that sent the command. OFF is a local-only pseudo
        state (not represented on the bus), so it's never overwritten here.
        """
        if value is None or self._attr_hvac_mode == HVACMode.OFF:
            return
        self._attr_hvac_mode = HVACMode.HEAT if value else HVACMode.COOL
        self.async_write_ha_state()

    async def _update_temperature(self, is_initial: bool = False) -> None:
        """Request current and target temperatures from KNX bus."""
        if "Istwert" in self._datapoints:
            await self.knx_gateway.async_read_group_address(
                self._datapoints["Istwert"], is_initial=is_initial
            )

        if self._target_dp_key in self._datapoints:
            await self.knx_gateway.async_read_group_address(
                self._datapoints[self._target_dp_key], is_initial=is_initial
            )

        if "WindowContact" in self._datapoints:
            await self.knx_gateway.async_read_group_address(
                self._datapoints["WindowContact"], is_initial=is_initial
            )

    async def async_set_temperature(self, **kwargs: Any) -> None:
        """Set new target temperature."""
        self._raise_if_unavailable()
        temperature = kwargs.get(ATTR_TEMPERATURE)
        if temperature is None:
            return

        try:
            # Write to Sollwert address using DPT 9.001 (2-byte float)
            if "Sollwert" in self._datapoints:
                await self.knx_gateway.async_send_telegram(
                    self._datapoints["Sollwert"], float(temperature), "temperature"
                )
                self._target_temperature = temperature
                self.async_write_ha_state()
                _LOGGER.info("Set temperature for %s to %.1f°C", self.name, temperature)
            else:
                _LOGGER.error("No Sollwert datapoint for %s", self.name)

        except Exception as e:
            _LOGGER.error("Error setting temperature for %s: %s", self.name, e)

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        """Set new HVAC mode."""
        self._raise_if_unavailable()
        if hvac_mode not in self._attr_hvac_modes:
            _LOGGER.warning("Unsupported HVAC mode: %s", hvac_mode)
            return

        self._attr_hvac_mode = hvac_mode

        # For H6 there is no explicit on/off control: OFF lowers the bus setpoint
        # to minimum. We remember the user's setpoint (without clobbering
        # _target_temperature) so HEAT can restore it instead of min_temp.
        if hvac_mode == HVACMode.OFF:
            if self._target_temperature is not None:
                self._setpoint_before_off = self._target_temperature
            if "Sollwert" in self._datapoints:
                await self.knx_gateway.async_send_telegram(
                    self._datapoints["Sollwert"], float(self._attr_min_temp), "temperature"
                )
        elif hvac_mode == HVACMode.HEAT:
            temp = getattr(self, "_setpoint_before_off", None) or self._target_temperature
            await self.async_set_temperature(temperature=temp or 20.0)
            if self._cooling_capable and "UmschaltenHeitzenKühlen" in self._datapoints:
                ga = self._datapoints["UmschaltenHeitzenKühlen"]
                await self.knx_gateway.async_send_telegram(ga, 1, "binary")
                # Our own outgoing telegram never loops back as "incoming", so
                # sibling H6 entities on this shared GA would never hear it —
                # fan it out to their listeners the same way a real bus echo would (#141).
                await self.knx_gateway.process_incoming_value(ga, True, "binary")
        elif hvac_mode == HVACMode.COOL:
            if self._cooling_capable and "UmschaltenHeitzenKühlen" in self._datapoints:
                ga = self._datapoints["UmschaltenHeitzenKühlen"]
                await self.knx_gateway.async_send_telegram(ga, 0, "binary")
                await self.knx_gateway.process_incoming_value(ga, False, "binary")

        self.async_write_ha_state()

    async def async_update(self) -> None:
        """Refresh coordinator state without actively polling KNX again."""
        await self.coordinator.async_request_refresh()
