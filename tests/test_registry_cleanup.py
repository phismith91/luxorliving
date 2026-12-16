"""Stale light/switch registry entries are removed when a channel changes platform (#254)."""

from unittest.mock import Mock, patch

from homeassistant.const import Platform

from custom_components.luxor_living import _async_remove_stale_light_switch_entries
from custom_components.luxor_living.const import DOMAIN
from custom_components.luxor_living.mapped_entity import MappedEntity


def _mapped(platform, unique_id="u1"):
    return MappedEntity(
        platform=platform,
        unique_id=unique_id,
        name="Utility Socket",
        device_name="Test Device",
        device_id="dev_0",
        entity_type=platform.value,
        datapoints={},
        attributes={},
        parameters={},
    )


def _registry(existing: dict[tuple[str, str], str]):
    """existing maps (domain, unique_id) -> config_entry_id."""
    registry = Mock()
    registry.async_get_entity_id.side_effect = lambda domain, platform, uid: (
        f"{domain}.{uid}" if (domain, uid) in existing and platform == DOMAIN else None
    )
    registry.async_get.side_effect = lambda entity_id: Mock(
        config_entry_id=existing[tuple(entity_id.split(".", 1))]
    )
    return registry


async def _run(mapped, existing):
    entry = Mock(entry_id="entry_1")
    mapper = Mock()
    mapper.entities = mapped
    mapper.get_entities_by_platform.side_effect = lambda p: [e for e in mapped if e.platform == p]
    registry = _registry(existing)
    with patch("custom_components.luxor_living.er.async_get", return_value=registry):
        removed = await _async_remove_stale_light_switch_entries(Mock(), entry, mapper)
    return removed, registry


async def test_switch_entity_removes_old_light_entry():
    removed, registry = await _run([_mapped(Platform.SWITCH)], {("light", "u1"): "entry_1"})
    assert removed == 1
    registry.async_remove.assert_called_once_with("light.u1")


async def test_light_entity_removes_old_switch_entry():
    removed, registry = await _run([_mapped(Platform.LIGHT)], {("switch", "u1"): "entry_1"})
    assert removed == 1
    registry.async_remove.assert_called_once_with("switch.u1")


async def test_entry_of_other_config_entry_is_kept():
    removed, registry = await _run([_mapped(Platform.SWITCH)], {("light", "u1"): "other_entry"})
    assert removed == 0
    registry.async_remove.assert_not_called()


async def test_no_overlap_removes_nothing():
    removed, registry = await _run([_mapped(Platform.SWITCH), _mapped(Platform.LIGHT, "u2")], {})
    assert removed == 0
    registry.async_remove.assert_not_called()


async def test_only_light_and_switch_domains_are_touched():
    sensor = _mapped(Platform.SENSOR)
    removed, registry = await _run([sensor], {("light", "u1"): "entry_1"})
    assert removed == 0
    registry.async_remove.assert_not_called()
