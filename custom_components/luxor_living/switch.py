"""Switch platform for LUXORliving: channels the user declares a switch (#254)."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from homeassistant.components.switch import SwitchDeviceClass, SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from xknx.telegram.address import GroupAddress

from .coordinator import LuxorLivingCoordinator
from .entity import LuxorLivingEntity
from .knx_gateway import LuxorKNXGateway

_LOGGER = logging.getLogger(__name__)

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up LUXORliving switches from a config entry."""
    state = entry.runtime_data
    mapper = state.mapper
    if not mapper or not state.coordinator:
        _LOGGER.debug("No mapper or coordinator, skipping switch setup")
        return

    mapped = mapper.get_entities_by_platform(Platform.SWITCH)
    if not mapped:
        return
    _LOGGER.info("Creating %d switch entities", len(mapped))
    async_add_entities(
        [LuxorLivingSwitch(state.coordinator, entry, m, state.knx_gateway) for m in mapped]
    )


class LuxorLivingSwitch(LuxorLivingEntity, SwitchEntity):
    """A switching actuator channel exposed as a Home Assistant switch."""

    def __init__(
        self,
        coordinator: LuxorLivingCoordinator,
        entry: ConfigEntry,
        mapped_entity: Any,
        knx_gateway: LuxorKNXGateway,
    ) -> None:
        super().__init__(coordinator, entry, mapped_entity)
        self._knx_gateway = knx_gateway
        self._attr_is_on = False
        self._command_times: list[float] = []

        datapoints = mapped_entity.datapoints
        self._address_on: str | None = datapoints.get("OnOff") or datapoints.get("SchaltenOnOff")
        self._address_status: str | None = datapoints.get("StatusOnOff") or datapoints.get(
            "status@OnOff"
        )
        # Status and control address both: a GroupValueResponse can arrive on either.
        self._listen_addresses: list[str] = []
        if self._address_status:
            self._listen_addresses.append(self._address_status)
        if self._address_on and self._address_on != self._address_status:
            self._listen_addresses.append(self._address_on)

        attributes = mapped_entity.attributes if isinstance(mapped_entity.attributes, dict) else {}
        if attributes.get("device_class") in {c.value for c in SwitchDeviceClass}:
            self._attr_device_class = SwitchDeviceClass(attributes["device_class"])
        if attributes.get("icon"):
            self._attr_icon = attributes["icon"]

    # shortcut: copy of the light's limiter, merge into LuxorLivingEntity when a third platform needs it
    def _is_rate_limited(self) -> bool:
        """Block a command loop: 5 or more commands within one second."""
        now = time.time()
        self._command_times = [t for t in self._command_times if now - t <= 1.0]
        if len(self._command_times) >= 5:
            _LOGGER.warning("Rate limiting switch %s: too many commands in 1 second", self.name)
            return True
        self._command_times.append(now)
        return False

    async def async_added_to_hass(self) -> None:
        """Register listeners and read the current state once."""
        await super().async_added_to_hass()
        for addr in self._listen_addresses:
            self._knx_gateway.register_listener(addr, self._handle_knx_update)

        if not self._knx_gateway._connected:
            for _ in range(50):
                if self._knx_gateway._connected:
                    break
                await asyncio.sleep(0.1)
            if not self._knx_gateway._connected:
                _LOGGER.error(
                    "KNX not connected after 5s for switch '%s', skipping initial read", self.name
                )
                return

        read_address = self._address_status or self._address_on
        if read_address:
            await self._knx_gateway.async_read_group_address(read_address, is_initial=True)
        else:
            _LOGGER.warning("Switch '%s' has no address to read its state from", self.name)

    def _handle_knx_update(self, group_address: str, value: Any) -> None:
        """Handle a telegram on the status or control address."""
        valid = [
            str(GroupAddress(a)) for a in (self._address_on, self._address_status) if a is not None
        ]
        if group_address in valid:
            self._attr_is_on = bool(value)
            self.async_write_ha_state()

    async def _async_send(self, on: bool) -> None:
        self._raise_if_unavailable()
        if self._is_rate_limited() or not self._address_on:
            return
        if await self._knx_gateway.async_send_telegram(self._address_on, on, "binary"):
            self._attr_is_on = on
            self.async_write_ha_state()

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn the switch on."""
        await self._async_send(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn the switch off."""
        await self._async_send(False)

    async def async_will_remove_from_hass(self) -> None:
        """Remove KNX listeners."""
        for addr in self._listen_addresses:
            self._knx_gateway.unregister_listener(addr, self._handle_knx_update)
        await super().async_will_remove_from_hass()
