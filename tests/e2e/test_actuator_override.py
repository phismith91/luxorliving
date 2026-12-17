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
                "channel": 2,  # the builder writes LXP channel 1; LUXORplug counts from 1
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
    override = {"actuators": [{"device_id": "dev_0", "channel": 2, "platform": "switch"}]}
    mapper = await _mapper(tmp_path, override, roles=DIMMING)
    assert [e.entity_type for e in _channel_entities(mapper)] == ["dimmable_light"]
    assert "dimmer" in caplog.text


SHARED_GA_LXP = """<?xml version="1.0" encoding="UTF-8"?>
<project xmlns="http://www.theben.de/LUXORplug/2016/12" name="Synthetic">
  <adapter address="192.168.1.50:3671"/>
  <devices>
    <device serialNumber="SN0" name="Test Device" appId="18468" address="1.1.1"
            id="dev_0" affected="1">
      <actuator name="Test Device Ch1" channel="0" id="ch_0" affected="1">
        <datapoint address="4096" role="OnOff" id="dp0"/>
      </actuator>
      <actuator name="Test Device Ch2" channel="1" id="ch_1" affected="1">
        <datapoint address="4096" role="OnOff" id="dp1"/>
      </actuator>
    </device>
  </devices>
</project>
"""


async def test_shared_group_address_keeps_unique_ids_apart(tmp_path):
    """Two channels on one group address stay distinct when one becomes a switch.

    Without it the switch keeps `dev_0_4096` next to the light `dev_0_4096`, and the
    registry cleanup would delete a live entity at every start.
    """
    path = tmp_path / "p.lxp"
    path.write_text(SHARED_GA_LXP, encoding="utf-8")
    override = {"actuators": [{"device_id": "dev_0", "channel": 2, "platform": "switch"}]}
    mapper = EntityMapper(await LXPParser(path).parse(), overrides=override)
    ids = sorted(e.unique_id for e in _channel_entities(mapper))
    assert len(ids) == len(set(ids)) == 2
    by_platform = {e.platform: e.unique_id for e in _channel_entities(mapper)}
    assert by_platform[Platform.LIGHT] == "dev_0_4096"
    assert by_platform[Platform.SWITCH] == "dev_0_4096_ch1"
