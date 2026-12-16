"""Tests for async_setup_entry retry behaviour (ConfigEntryNotReady)."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.const import CONF_HOST
from homeassistant.exceptions import ConfigEntryNotReady

from custom_components.luxor_living import async_setup_entry, async_update_options
from custom_components.luxor_living.const import (
    CONF_CONNECTION_TYPE,
    CONF_LXP_FILE,
    CONF_SIMULATION_MODE,
)
from custom_components.luxor_living.integration_state import IntegrationState


def _make_hass():
    hass = MagicMock()
    hass.data = {}
    hass.http.register_view = MagicMock()
    hass.config.path = MagicMock(return_value="/config")
    hass.async_add_executor_job = AsyncMock(return_value={})
    return hass


def _make_entry(simulation_mode=False):
    entry = MagicMock()
    entry.entry_id = "entry_retry"
    entry.data = {
        CONF_LXP_FILE: "/config/test.lxp",
        CONF_HOST: "192.168.1.3",
        CONF_CONNECTION_TYPE: "tunneling",
        CONF_SIMULATION_MODE: simulation_mode,
    }
    entry.options = {}
    entry.runtime_data = None
    return entry


@pytest.mark.asyncio
async def test_gateway_unreachable_raises_config_entry_not_ready():
    """Non-simulation gateway failure must raise ConfigEntryNotReady (HA retries)."""
    hass = _make_hass()
    entry = _make_entry(simulation_mode=False)

    gateway = MagicMock()
    gateway.async_setup = AsyncMock(return_value=False)
    gateway.async_disconnect = AsyncMock()

    with (
        patch("custom_components.luxor_living.Path") as mock_path,
        patch(
            "custom_components.luxor_living.LXPParser.parse_cached",
            new=AsyncMock(return_value=MagicMock()),
        ),
        patch("custom_components.luxor_living.EntityMapper") as mock_mapper,
        patch("custom_components.luxor_living.LuxorKNXGateway", return_value=gateway),
    ):
        mock_path.return_value.expanduser.return_value.exists.return_value = True
        mock_mapper.return_value.entities = []

        with pytest.raises(ConfigEntryNotReady):
            await async_setup_entry(hass, entry)

    # Each retry builds a new gateway, so the failed one has to release its session
    gateway.async_disconnect.assert_awaited_once()


@pytest.mark.asyncio
async def test_discovered_sensor_is_saved_as_changed_data():
    """HA only saves when the new data differs from the old data."""
    hass = _make_hass()
    hass.async_create_task = MagicMock(side_effect=lambda c: getattr(c, "close", lambda: None)())
    entry = _make_entry()
    entry.data["discovered_sensors"] = {"1/1/1": {"address": "1/1/1"}}

    gateway = MagicMock()
    gateway.async_setup = AsyncMock(return_value=False)
    gateway.async_disconnect = AsyncMock()

    with (
        patch("custom_components.luxor_living.Path") as mock_path,
        patch(
            "custom_components.luxor_living.LXPParser.parse_cached",
            new=AsyncMock(return_value=MagicMock()),
        ),
        patch("custom_components.luxor_living.EntityMapper") as mock_mapper,
        patch("custom_components.luxor_living.LuxorKNXGateway", return_value=gateway),
    ):
        mock_path.return_value.expanduser.return_value.exists.return_value = True
        mock_mapper.return_value.entities = []
        with pytest.raises(ConfigEntryNotReady):
            await async_setup_entry(hass, entry)

    on_discovered = gateway.register_discovery_callback.call_args.args[0]
    on_discovered({"address": "2/2/2"})

    saved = hass.config_entries.async_update_entry.call_args.kwargs["data"]
    assert set(saved["discovered_sensors"]) == {"1/1/1", "2/2/2"}
    assert saved != entry.data


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "data_update,options,reloads",
    [
        ({"discovered_sensors": {"2/2/2": {}}}, {}, False),
        ({"password": "new"}, {}, True),
        ({}, {"scan_interval": 60}, True),
    ],
)
async def test_update_listener_reloads_only_for_settings(data_update, options, reloads):
    """A persisted discovery has its own debounced reload; the listener must not add one."""
    loaded = {CONF_HOST: "192.168.1.3", "password": "old"}
    entry = MagicMock()
    entry.runtime_data = IntegrationState(
        mapper=MagicMock(), config=dict(loaded), overrides={}, options={}
    )
    entry.data = {**loaded, **data_update}
    entry.options = options
    hass = MagicMock()
    hass.config_entries.async_reload = AsyncMock()

    await async_update_options(hass, entry)

    assert hass.config_entries.async_reload.await_count == int(reloads)
