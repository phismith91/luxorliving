"""The LUXORliving integration."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any, Mapping

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import CONF_HOST, Platform
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import ConfigEntryNotReady, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from .const import (
    CONF_CONNECTION_TYPE,
    CONF_DISCOVERY_TIMEOUT,
    CONF_LXP_FILE,
    CONF_LXP_PROJECT,
    CONF_PASSWORD,
    CONF_SCAN_INTERVAL,
    CONF_SIMULATION_MODE,
    CONF_USERNAME,
    DEFAULT_CONNECTION_TYPE,
    DEFAULT_DISCOVERY_TIMEOUT,
    DEFAULT_HTTP_PORT,
    DEFAULT_PORT,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    SAMPLE_PROJECT_FILENAME,
)
from .coordinator import LuxorLivingCoordinator
from .entity_mapper import EntityMapper
from .health_view import LuxorLivingHealthView
from .integration_state import IntegrationState
from .knx_gateway import LuxorKNXGateway, compute_no_read_addresses
from .lxp_parser import LXPParser
from .overrides import load_overrides
from .push_view import LuxorLivingPushView

_LOGGER = logging.getLogger(__name__)

# Only include implemented platforms
PLATFORMS: list[Platform] = [
    Platform.LIGHT,
    Platform.SWITCH,
    Platform.BINARY_SENSOR,
    Platform.SENSOR,
    Platform.CLIMATE,
    Platform.COVER,
]


_SERVICE_SCHEMA = vol.Schema(
    {vol.Optional("entry_id"): cv.string, vol.Optional("platform"): cv.string}
)

# Deterministic on-disk name for a project fetched by entry id, so there is one
# live file per gateway and it is trivially findable (see async_remove_entry).
PROJECT_STORAGE_PATH = ".storage/luxor_living.{entry_id}.lxp"


def _bundled_sample_project() -> Path:
    """Return the path of the sample project shipped with the integration."""
    return Path(__file__).parent / SAMPLE_PROJECT_FILENAME


async def _async_fetch_project_to_storage(
    hass: HomeAssistant,
    *,
    entry_id: str,
    host: str,
    username: str,
    password: str,
    project_name: str,
) -> str | None:
    """Download the project file from the gateway and store it under .storage.

    Used at setup when the entry knows only the project *name* on the gateway.
    Returns the stored path, or ``None`` when the download fails - a missing
    project must log and fail setup rather than raise, matching the existing
    behaviour for a missing local file.

    The file is keyed by entry id, so repeated setups overwrite the same path
    instead of accumulating copies (the old upload path leaked one per upload).
    """
    from homeassistant.helpers.aiohttp_client import async_get_clientsession
    from homeassistant.util.ssl import SSLCipherList

    from .rest_client import (
        AuthenticationError,
        BAOSRestClient,
        ProjectFileError,
        ProjectFileUnsupportedError,
    )

    session = async_get_clientsession(hass, verify_ssl=False, ssl_cipher=SSLCipherList.INSECURE)
    try:
        async with BAOSRestClient(host, port=DEFAULT_HTTP_PORT, session=session) as client:
            await client.login(username, password)
            content = await client.fetch_project_file(project_name)
    except AuthenticationError as err:
        _LOGGER.error("Authentication failed while fetching the project file: %s", err)
        return None
    except (ProjectFileUnsupportedError, ProjectFileError) as err:
        _LOGGER.error("Could not fetch project file %r from %s: %s", project_name, host, err)
        return None

    storage_path = Path(hass.config.path(PROJECT_STORAGE_PATH.format(entry_id=entry_id)))
    try:
        await hass.async_add_executor_job(storage_path.write_bytes, content)
    except OSError as err:
        _LOGGER.error("Could not store the downloaded project file: %s", err)
        return None

    _LOGGER.info("Stored project file %r from %s at %s", project_name, host, storage_path)
    return str(storage_path)


def _service_entries(hass: HomeAssistant, call: ServiceCall) -> list[ConfigEntry]:
    """Loaded entries of this integration, narrowed to ``entry_id`` when given."""
    entries = [
        e for e in hass.config_entries.async_entries(DOMAIN) if e.state is ConfigEntryState.LOADED
    ]
    entry_id = call.data.get("entry_id")
    if entry_id:
        entries = [e for e in entries if e.entry_id == entry_id]
        if not entries:
            raise ServiceValidationError(f"No loaded LUXORliving entry with id {entry_id}")
    return entries


async def _async_service_reload(call: ServiceCall) -> None:
    """Reload one entry (``entry_id``) or all loaded entries."""
    for entry in _service_entries(call.hass, call):
        await call.hass.config_entries.async_reload(entry.entry_id)


async def _async_remove_stale_light_switch_entries(
    hass: HomeAssistant, entry: ConfigEntry, mapper: EntityMapper
) -> int:
    """Remove the registry entry of the other domain when a channel changed light <-> switch.

    The unique_id of a channel is the same for light and switch (#254), so an override
    added or removed later would leave an "unavailable" ghost entity behind.
    """
    if not mapper.override_handler.trusted:
        _LOGGER.warning(
            "The overrides file or its 'actuators' section is unusable; "
            "not removing any light or switch entity until it is fixed"
        )
        return 0
    registry = er.async_get(hass)
    removed = 0
    for platform, other in ((Platform.SWITCH, "light"), (Platform.LIGHT, "switch")):
        for mapped in mapper.get_entities_by_platform(platform):
            entity_id = registry.async_get_entity_id(other, DOMAIN, mapped.unique_id)
            record = registry.async_get(entity_id) if entity_id else None
            if record and record.config_entry_id == entry.entry_id:
                registry.async_remove(entity_id)
                removed += 1
                _LOGGER.info(
                    "Removed stale %s entity %s (channel is now a %s)",
                    other,
                    entity_id,
                    platform.value,
                )
    return removed


async def _async_service_list_entities(call: ServiceCall) -> None:
    """List the real entity IDs (from the entity registry) as a persistent notification."""
    hass = call.hass
    platform_filter = call.data.get("platform")
    registry = er.async_get(hass)
    lines = []
    for entry in _service_entries(hass, call):
        mapper = entry.runtime_data.mapper
        for entity in mapper.entities if mapper else []:
            if platform_filter and entity.platform.value != platform_filter:
                continue
            entity_id = registry.async_get_entity_id(
                entity.platform.value, DOMAIN, entity.unique_id
            )
            record = registry.async_get(entity_id) if entity_id else None
            # No record: not usable as an entity ID. Other owner: same unique_id (e.g. health).
            if not record or record.config_entry_id != entry.entry_id:
                continue
            lines.append((entity_id, f"- `{entity_id}`: {entity.name} ({entity.device_name})"))

    message = "**LUXORliving Entities**\n\n"
    if platform_filter:
        message += f"Filtered by platform: {platform_filter}\n\n"
    message += "\n".join(line for _, line in sorted(lines)) if lines else "No entities found."

    await hass.services.async_call(
        "persistent_notification",
        "create",
        {"title": "LUXORliving Entity List", "message": message},
    )


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up LUXORliving from a config entry."""
    _LOGGER.debug("LUXORliving setup started")

    # Register health check endpoint (only once per integration)
    if not hass.data.get(DOMAIN, {}).get("_health_registered"):
        hass.http.register_view(LuxorLivingHealthView(hass))
        hass.data.setdefault(DOMAIN, {})
        hass.data[DOMAIN]["_health_registered"] = True
        _LOGGER.debug("Health check endpoint registered at /api/luxor_living/health")

    # Register push endpoint (webhook / websocket forwarder) (only once)
    if not hass.data.get(DOMAIN, {}).get("_push_registered"):
        hass.http.register_view(LuxorLivingPushView(hass))
        hass.data.setdefault(DOMAIN, {})
        hass.data[DOMAIN]["_push_registered"] = True
        _LOGGER.debug("Push endpoint registered at /api/luxor_living/push")

    # Get configuration
    lxp_file = entry.data.get(CONF_LXP_FILE)
    lxp_project = entry.data.get(CONF_LXP_PROJECT)
    host = entry.data.get(CONF_HOST, "localhost")
    port = DEFAULT_PORT  # Always use KNX/IP default port 3671
    username = entry.data.get(CONF_USERNAME, "admin")
    password = entry.data.get(CONF_PASSWORD, "admin")
    connection_type = entry.data.get(CONF_CONNECTION_TYPE, DEFAULT_CONNECTION_TYPE)
    simulation_mode = entry.options.get(
        CONF_SIMULATION_MODE, entry.data.get(CONF_SIMULATION_MODE, False)
    )
    discovery_timeout = entry.options.get(
        CONF_DISCOVERY_TIMEOUT, entry.data.get(CONF_DISCOVERY_TIMEOUT, DEFAULT_DISCOVERY_TIMEOUT)
    )

    if not lxp_file and lxp_project:
        # The config flow stored only the project *name* on the gateway; fetch it
        # again so setup stays path-based and the file is never stale on disk.
        lxp_file = await _async_fetch_project_to_storage(
            hass,
            entry_id=entry.entry_id,
            host=host,
            username=username,
            password=password,
            project_name=lxp_project,
        )
        if lxp_file:
            # Persist the resolved path so a reload reuses it without a download.
            hass.config_entries.async_update_entry(
                entry, data={**entry.data, CONF_LXP_FILE: lxp_file}
            )

    if not lxp_file and simulation_mode:
        # Simulation has no gateway to fetch a project from, and the user may not
        # have a real .lxp export to hand (that is the point of simulation). Use
        # the bundled sample instead of failing setup.
        #
        # The bundled path is used directly, never copied into .storage: it lives
        # inside the integration directory, which async_remove_entry must not
        # touch, and copying it per entry would leave a stray file behind.
        sample = _bundled_sample_project()
        if sample.is_file():
            lxp_file = str(sample)
            _LOGGER.info(
                "Simulation mode without a project file: using the bundled sample "
                "project (%s). It contains invented devices and group addresses.",
                sample.name,
            )
        else:  # pragma: no cover - only if the package is broken
            _LOGGER.error(
                "Simulation mode needs a project, but the bundled sample file %s is "
                "missing. Reinstall the integration, or select an .lxp file.",
                sample,
            )

    if not lxp_file:
        _LOGGER.error(
            "No LXP project configured - setup cannot continue. Select an .lxp "
            "project file, or enable simulation mode to use the bundled sample."
        )
        return False

    # Parse LXP file
    lxp_path = Path(lxp_file).expanduser()

    if lxp_path and lxp_path.exists():
        _LOGGER.info("Parsing LXP file: %s", lxp_path)
        try:
            # Optional: include_unaffected controlled via overrides 'include_unaffected'
            config_dir = Path(hass.config.path(""))
            overrides = await hass.async_add_executor_job(load_overrides, config_dir)
            include_unaffected = bool(overrides.get("include_unaffected", False))

            project = await LXPParser.parse_cached(
                str(lxp_path), include_unaffected=include_unaffected
            )

            # Create entity mapper
            mapper = EntityMapper(project, overrides=overrides)
            entity_count = len(mapper.entities)
            # Successful mapping is a normal fact, not a problem: WARNING here made
            # every healthy startup look broken in the HA log.
            _LOGGER.info("Mapped %d entities from LXP project", entity_count)

            # Create type-safe integration state
            state = IntegrationState(
                mapper=mapper,
                config=dict(entry.data),
                overrides=overrides,
                entry=entry,
                options=dict(entry.options),
            )

            # Store state on config entry (HA runtime_data pattern)
            entry.runtime_data = state
        except FileNotFoundError:
            _LOGGER.error("LXP file not found: %s", lxp_path)
            return False
        except Exception:
            _LOGGER.exception("Failed to parse LXP file %s", lxp_path)
            return False
    else:
        _LOGGER.error("LXP file not found: %s - cannot load entities", lxp_file)
        return False

    # Initialize KNX Gateway with REST API credentials
    knx_gateway = LuxorKNXGateway(
        hass=hass,
        host=host,
        port=port,
        username=username,
        password=password,
        http_port=DEFAULT_HTTP_PORT,
        connection_type=connection_type,
        simulation_mode=simulation_mode,
        discovery_timeout=discovery_timeout,
    )

    # Load previously discovered sensors from config entry
    discovered_sensors = entry.data.get("discovered_sensors", {})
    if discovered_sensors:
        knx_gateway.load_discovered_sensors(discovered_sensors)
        _LOGGER.info("Loaded %d discovered sensors from config", len(discovered_sensors))

    # Register discovery callback to persist new sensors (with debouncing)
    _reload_scheduled = False

    def _on_sensor_discovered(sensor_info: dict) -> None:
        """Persist newly discovered sensor to config entry."""
        nonlocal _reload_scheduled

        _LOGGER.info("New sensor discovered: %s", sensor_info["address"])

        # Update config entry data
        # Copy the nested dict too: HA only saves when old and new data differ
        sensors = {**entry.data.get("discovered_sensors", {})}
        sensors[sensor_info["address"]] = sensor_info
        new_data = {**entry.data, "discovered_sensors": sensors}
        hass.config_entries.async_update_entry(entry, data=new_data)

        # Trigger sensor platform reload only once (debounced by gateway)
        if not _reload_scheduled:
            _reload_scheduled = True
            hass.async_create_task(hass.config_entries.async_reload(entry.entry_id))

            # Reset flag after a delay
            async def reset_flag():
                await asyncio.sleep(5)  # Allow time for reload to complete
                nonlocal _reload_scheduled
                _reload_scheduled = False

            hass.async_create_task(reset_flag())

    knx_gateway.register_discovery_callback(_on_sensor_discovered)

    # Collect all known LXP addresses and sensor types from EntityMapper
    known_addresses = set()
    sensor_types = {}  # {address: sensor_type}

    if mapper:
        for entity in mapper.entities:
            # Add all datapoint addresses from entity
            for role, address in entity.datapoints.items():
                if isinstance(address, int):
                    # Convert int address to group address string
                    ga_str = f"{(address >> 11) & 0x1F}/{(address >> 8) & 0x07}/{address & 0xFF}"
                    known_addresses.add(ga_str)

                    # Map sensor roles to types for logging
                    role_to_type = {
                        "Temperature": "temperature",
                        "Temperatur": "temperature",
                        "Humidity": "humidity",
                        "Brightness": "illuminance",
                        "HelligkeitMitte": "illuminance",
                        "HelligkeitLinks": "illuminance",
                        "HelligkeitRechts": "illuminance",
                        "Pressure": "pressure",
                        "WindSpeed": "wind_speed",
                        "Windgeschwindigkeit": "wind_speed",
                    }
                    if role in role_to_type:
                        sensor_types[ga_str] = role_to_type[role]

                elif isinstance(address, str):
                    known_addresses.add(address)

        knx_gateway.set_known_addresses(known_addresses)
        knx_gateway.set_no_read_addresses(compute_no_read_addresses(mapper.entities))
        knx_gateway.set_sensor_types(sensor_types)
        _LOGGER.info("Excluded %d known LXP addresses from auto-discovery", len(known_addresses))
        _LOGGER.info("Registered %d sensor type mappings for accurate logging", len(sensor_types))

    # Connect to gateway
    if not await knx_gateway.async_setup():
        _LOGGER.error("Failed to connect to KNX gateway")
        # In simulation mode we continue; otherwise raise ConfigEntryNotReady so
        # Home Assistant retries setup automatically (e.g. after a brief outage)
        # instead of leaving the integration permanently failed.
        if not simulation_mode:
            # The retry builds a new gateway; release this one's session first
            await knx_gateway.async_disconnect()
            raise ConfigEntryNotReady(f"Unable to connect to KNX gateway at {host}")

    # Note: Datapoint mapping is now loaded in knx_gateway.async_setup()
    # via _async_load_datapoint_mapping() which fetches from REST API

    # Store gateway in integration state (type-safe)
    state = entry.runtime_data
    state.knx_gateway = knx_gateway

    # If configured, start WebSocket push client
    push_ws_url = entry.options.get("push_ws_url", entry.data.get("push_ws_url"))
    push_ws_token = entry.options.get("push_ws_token", entry.data.get("push_ws_token"))
    if push_ws_url:
        try:
            from .push_client import PushClient, redact_url

            push_client = PushClient(hass, entry.entry_id, push_ws_url, push_ws_token)
            push_client.start()
            state.push_client = push_client
            _LOGGER.info(
                "Started push client for entry %s -> %s", entry.entry_id, redact_url(push_ws_url)
            )
        except Exception as err:
            _LOGGER.exception("Failed to start push client: %s", err)

    # Provide GA→labels to gateway for log enrichment (Name + ID)
    try:
        ga_label_map = mapper.get_group_address_label_map()
        ia_label_map = mapper.get_individual_address_label_map()
        knx_gateway.set_group_address_labels(ga_label_map)
        knx_gateway.set_individual_address_labels(ia_label_map)
    except (AttributeError, KeyError) as err:
        _LOGGER.debug("Could not build GA/IA label maps: %s", err)

    # Initialize Data Coordinator with scan interval from options
    scan_interval = entry.options.get(
        CONF_SCAN_INTERVAL,
        entry.data.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
    )
    coordinator = LuxorLivingCoordinator(hass, knx_gateway, entry, scan_interval)

    # Fetch initial data
    await coordinator.async_config_entry_first_refresh()

    # Store coordinator in integration state (type-safe)
    state = entry.runtime_data
    state.coordinator = coordinator

    if mapper:
        await _async_remove_stale_light_switch_entries(hass, entry, mapper)

    # Forward setup to platforms
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    # Register device with configuration URL
    device_registry = dr.async_get(hass)
    device_registry.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, entry.entry_id)},
        manufacturer="Theben",
        model="LUXORliving",
        name="LUXORliving Gateway",
        configuration_url="https://github.com/phismith91/luxorliving/blob/main/docs/USER_GUIDE.md",
    )

    # Services are domain-wide: register once, resolve the entries per call
    if not hass.services.has_service(DOMAIN, "reload"):
        hass.services.async_register(
            DOMAIN, "reload", _async_service_reload, schema=_SERVICE_SCHEMA
        )
        hass.services.async_register(
            DOMAIN, "list_entities", _async_service_list_entities, schema=_SERVICE_SCHEMA
        )

    # Register options update listener
    entry.async_on_unload(entry.add_update_listener(async_update_options))

    return True


def _without_discoveries(data: Mapping[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in data.items() if k != "discovered_sensors"}


async def async_update_options(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload when settings changed.

    HA also calls this when a discovered sensor is persisted; that path schedules
    its own debounced reload, so a second one here would restart the KNX connection.
    """
    state = getattr(entry, "runtime_data", None)
    if (
        isinstance(state, IntegrationState)
        and dict(entry.options) == state.options
        and _without_discoveries(entry.data) == _without_discoveries(state.config)
    ):
        return
    _LOGGER.info("Options updated, reloading entry")
    await hass.config_entries.async_reload(entry.entry_id)


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Delete stored files when the integration is removed.

    HA calls this only after the entry is fully removed. Without it the stored
    project file stayed behind forever.
    """
    candidates = [Path(hass.config.path(PROJECT_STORAGE_PATH.format(entry_id=entry.entry_id)))]
    stored = entry.data.get(CONF_LXP_FILE)
    if stored:
        candidates.append(Path(stored).expanduser())

    # Never delete a file shipped with the integration: the simulation fallback
    # points an entry at the bundled sample, which must survive removal.
    bundled = _bundled_sample_project().resolve()

    for path in candidates:
        # Only ever delete inside the HA config directory.
        try:
            resolved = path.resolve()
            if not path.is_file() or hass.config.path() not in str(resolved.parent):
                continue
            if resolved == bundled:
                _LOGGER.debug("Keeping bundled sample project %s", path)
                continue
            await hass.async_add_executor_job(path.unlink)
            _LOGGER.info("Removed stored project file %s", path)
        except OSError as err:
            _LOGGER.warning("Could not remove stored project file %s: %s", path, err)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    _LOGGER.info("Unloading LUXORliving integration")

    # Disconnect KNX gateway using type-safe state
    state = entry.runtime_data
    if state.knx_gateway:
        await state.knx_gateway.async_disconnect_for_unload()

    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)

    if unload_ok:
        # Stop push client if running
        try:
            if state.push_client:
                await state.push_client.stop()
        except Exception as err:
            _LOGGER.debug("Error stopping push client during unload: %s", err)

    return bool(unload_ok)


async def async_remove_config_entry_device(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    device_entry: dr.DeviceEntry,
) -> bool:
    """Allow manual deletion of a device that the integration no longer provides.

    A device is considered *current* when one of its identifiers matches either
    the gateway hub (``(DOMAIN, entry_id)``) or a ``device_id`` still present in
    the active entity mapping. Devices that disappeared from the LXP project
    (stale devices) carry no matching identifier and may be removed by the user;
    current devices are protected. When the entry has no runtime data (already
    torn down) every device is treated as stale.
    """
    current_ids: set[str] = {config_entry.entry_id}

    runtime_data = getattr(config_entry, "runtime_data", None)
    mapper = getattr(runtime_data, "mapper", None)
    if mapper is not None:
        for mapped_entity in mapper.entities:
            device_id = getattr(mapped_entity, "device_id", None)
            if device_id:
                current_ids.add(device_id)

    return not any(
        domain == DOMAIN and identifier in current_ids
        for domain, identifier in device_entry.identifiers
    )
