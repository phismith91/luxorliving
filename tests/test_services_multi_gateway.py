"""Services must work with several gateways and report real entity IDs."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.exceptions import ServiceValidationError

from custom_components.luxor_living import (
    _async_service_list_entities,
    _async_service_reload,
)
from custom_components.luxor_living.const import DOMAIN
from custom_components.luxor_living.entity_mapper import MappedEntity


def _entry(entry_id, entities=(), state=ConfigEntryState.LOADED):
    entry = MagicMock()
    entry.entry_id = entry_id
    entry.state = state
    entry.runtime_data.mapper.entities = list(entities)
    return entry


def _entity(unique_id, platform_value="light"):
    e = MagicMock(spec=MappedEntity)
    e.unique_id = unique_id
    e.name = f"name {unique_id}"
    e.device_name = "dev"
    e.platform = SimpleNamespace(value=platform_value)
    return e


def _call(entries, **data):
    hass = MagicMock()
    hass.config_entries.async_entries.return_value = entries
    hass.config_entries.async_reload = AsyncMock()
    hass.services.async_call = AsyncMock()
    return SimpleNamespace(hass=hass, data=data)


@pytest.mark.asyncio
async def test_reload_without_entry_id_reloads_every_loaded_entry():
    call = _call([_entry("a"), _entry("b"), _entry("c", state=ConfigEntryState.NOT_LOADED)])
    await _async_service_reload(call)
    ids = [c.args[0] for c in call.hass.config_entries.async_reload.await_args_list]
    assert ids == ["a", "b"]


@pytest.mark.asyncio
async def test_reload_with_entry_id_reloads_only_that_entry():
    call = _call([_entry("a"), _entry("b")], entry_id="b")
    await _async_service_reload(call)
    call.hass.config_entries.async_reload.assert_awaited_once_with("b")


@pytest.mark.asyncio
async def test_unknown_entry_id_raises():
    call = _call([_entry("a")], entry_id="nope")
    with pytest.raises(ServiceValidationError):
        await _async_service_reload(call)


@pytest.mark.asyncio
async def test_list_entities_covers_all_gateways_and_uses_registry_ids():
    call = _call(
        [_entry("a", [_entity("u1")]), _entry("b", [_entity("u2", "cover")])],
    )
    registry = MagicMock()
    registry.async_get_entity_id.side_effect = lambda platform, domain, uid: {
        "u1": "light.kitchen",
        "u2": "cover.blind",
    }[uid]
    owner = {"light.kitchen": "a", "cover.blind": "b"}
    registry.async_get.side_effect = lambda eid: SimpleNamespace(config_entry_id=owner[eid])
    with patch("custom_components.luxor_living.er.async_get", return_value=registry):
        await _async_service_list_entities(call)
    registry.async_get_entity_id.assert_any_call("light", DOMAIN, "u1")
    message = call.hass.services.async_call.await_args.args[2]["message"]
    assert "`light.kitchen`" in message and "`cover.blind`" in message


@pytest.mark.asyncio
async def test_list_entities_platform_filter_and_empty_result():
    call = _call([_entry("a", [_entity("u1")])], platform="climate")
    with patch("custom_components.luxor_living.er.async_get", return_value=MagicMock()):
        await _async_service_list_entities(call)
    message = call.hass.services.async_call.await_args.args[2]["message"]
    assert "Filtered by platform: climate" in message and "No entities found." in message


@pytest.mark.asyncio
async def test_list_entities_skips_ids_owned_by_another_gateway():
    """Every gateway maps a health sensor with the same unique_id; only the owner may list it."""
    call = _call(
        [
            _entry("a", [_entity("luxor_living_health", "binary_sensor")]),
            _entry("b", [_entity("luxor_living_health", "binary_sensor")]),
        ]
    )
    registry = MagicMock()
    registry.async_get_entity_id.return_value = "binary_sensor.health"
    registry.async_get.return_value = SimpleNamespace(config_entry_id="a")
    with patch("custom_components.luxor_living.er.async_get", return_value=registry):
        await _async_service_list_entities(call)
    message = call.hass.services.async_call.await_args.args[2]["message"]
    assert message.count("`binary_sensor.health`") == 1

    call.data = {"entry_id": "b"}
    with patch("custom_components.luxor_living.er.async_get", return_value=registry):
        await _async_service_list_entities(call)
    assert "No entities found." in call.hass.services.async_call.await_args.args[2]["message"]


@pytest.mark.asyncio
async def test_list_entities_skips_entities_without_registry_record():
    call = _call([_entry("a", [_entity("luxor_living_health", "binary_sensor")])])
    registry = MagicMock()
    registry.async_get_entity_id.return_value = None
    with patch("custom_components.luxor_living.er.async_get", return_value=registry):
        await _async_service_list_entities(call)
    message = call.hass.services.async_call.await_args.args[2]["message"]
    assert "luxor_living_health" not in message and "No entities found." in message
