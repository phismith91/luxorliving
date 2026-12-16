"""End-to-end: `actuators:` override turns a switching channel into a switch (#254)."""

from __future__ import annotations

import logging
from pathlib import Path

from homeassistant.const import Platform

from custom_components.luxor_living.entity_mapper import EntityMapper
from custom_components.luxor_living.lxp_parser import LXPParser

from .lxp_builder import build_lxp

SWITCHING = ["OnOff", "StatusOnOff"]
DIMMING = ["Dimmen%", "OnOff", "Status%"]


async def _mapper(tmp_path: Path, overrides: dict, roles: list[str] = SWITCHING) -> EntityMapper:
    xml = build_lxp(name="Test Device", app_id="18468", kind="actuator", affected="1", roles=roles)
    path = tmp_path / "p.lxp"
    path.write_text(xml, encoding="utf-8")
    return EntityMapper(await LXPParser(path).parse(), overrides=overrides)


def _channel_entities(mapper: EntityMapper) -> list:
    """Entities of the test channel (the mapper also adds a gateway health sensor)."""
    return [e for e in mapper.entities if e.entity_type != "health"]


def _platforms(mapper: EntityMapper) -> list[Platform]:
    return [e.platform for e in _channel_entities(mapper)]


async def test_no_override_stays_light(tmp_path):
    mapper = await _mapper(tmp_path, {})
    assert _platforms(mapper) == [Platform.LIGHT]


async def test_switch_override_by_channel(tmp_path):
    override = {
        "actuators": [
            {
                "device_id": "dev_0",
                "channel": 1,
                "platform": "switch",
                "device_class": "outlet",
                "name": "Utility Socket",
            }
        ]
    }
    mapper = await _mapper(tmp_path, override)
    assert _platforms(mapper) == [Platform.SWITCH]
    entity = _channel_entities(mapper)[0]
    assert entity.entity_type == "switch"
    assert entity.name == "Utility Socket"
    assert entity.attributes["device_class"] == "outlet"
    assert entity.unique_id == "dev_0_4096"
    assert entity.datapoints == {"OnOff": 4096, "StatusOnOff": 4097}


async def test_switch_override_by_address(tmp_path):
    mapper = await _mapper(tmp_path, {"actuators": [{"address": 4096, "platform": "switch"}]})
    assert _platforms(mapper) == [Platform.SWITCH]


async def test_light_override_keeps_light(tmp_path):
    mapper = await _mapper(tmp_path, {"actuators": [{"address": 4096, "platform": "light"}]})
    assert _platforms(mapper) == [Platform.LIGHT]


async def test_unmatched_entry_changes_nothing(tmp_path, caplog):
    mapper = await _mapper(tmp_path, {"actuators": [{"address": 9999, "platform": "switch"}]})
    assert _platforms(mapper) == [Platform.LIGHT]
    assert "matched no actuator" in caplog.text


async def test_invalid_platform_changes_nothing(tmp_path):
    mapper = await _mapper(tmp_path, {"actuators": [{"address": 4096, "platform": "fan"}]})
    assert _platforms(mapper) == [Platform.LIGHT]


async def test_dimmer_channel_is_not_overridden(tmp_path, caplog):
    caplog.set_level(logging.WARNING)
    override = {"actuators": [{"device_id": "dev_0", "channel": 1, "platform": "switch"}]}
    mapper = await _mapper(tmp_path, override, roles=DIMMING)
    assert [e.entity_type for e in _channel_entities(mapper)] == ["dimmable_light"]
    assert "dimmer" in caplog.text
