"""Tests that pin decision logic found unprotected by mutation testing (mutmut).

Each test names the behaviour it protects. They use the real parser/mapper objects
and the mock helpers from test_entity_mapper_extended.
"""

from __future__ import annotations

import logging
from textwrap import dedent

import pytest
from e2e.lxp_builder import build_lxp
from homeassistant.const import Platform
from test_entity_mapper_extended import _actuator, _datapoint, _device, _mapper, _sensor

from custom_components.luxor_living.entity_mapper import EntityMapper
from custom_components.luxor_living.lxp_parser import LXPParser
from custom_components.luxor_living.mapped_entity import MappedEntity

# ── unique_id de-duplication ──────────────────────────────────────────────────


def _entity(platform: Platform, uid: str, channel: int | None = None) -> MappedEntity:
    attrs = {} if channel is None else {"channel": channel}
    return MappedEntity(
        platform=platform,
        unique_id=uid,
        name=uid,
        device_name="d",
        device_id="d",
        entity_type="x",
        datapoints={},
        attributes=attrs,
        parameters={},
    )


def test_dedupe_renames_later_same_platform_collisions_and_keeps_first():
    mapper = _mapper([])
    mapper.entities = [
        _entity(Platform.LIGHT, "a", 1),
        _entity(Platform.LIGHT, "a", 2),  # has channel -> a_ch2
        _entity(Platform.LIGHT, "a"),  # no channel -> a_2
        _entity(Platform.LIGHT, "a"),  # a_2 taken -> a_3
        _entity(Platform.SENSOR, "a"),  # other platform: untouched
    ]
    mapper._deduplicate_unique_ids()
    assert [e.unique_id for e in mapper.entities] == ["a", "a_ch2", "a_2", "a_3", "a"]


# ── control address of an actuator (decides unique_id) ────────────────────────


@pytest.mark.parametrize(
    "roles, expected",
    [
        ({"OnOff": 5, "SchaltenOnOff": 6}, 5),
        ({"SchaltenOnOff": 6, "UpDown": 7}, 6),
        ({"UpDown": 7, "Dimmen%": 8}, 7),
        ({"Foo": 9, "Dimmen%": 8}, 8),
    ],
)
def test_actuator_unique_id_uses_first_control_address_in_priority_order(roles, expected):
    dps = [_datapoint(r, a) for r, a in roles.items()]
    device = _device("Dev", actuators=[_actuator("Ch", 1, dps)], device_id="dev")
    entities = [e for e in _mapper([device]).entities if e.entity_type != "health"]
    assert [e.unique_id for e in entities] == [f"dev_{expected}"]


# ── legacy override key ───────────────────────────────────────────────────────


def test_map_onoff_to_binary_override_is_reported_only_when_set(caplog):
    with caplog.at_level(logging.WARNING):
        _mapper([], overrides={"map_onoff_to_binary": True})
    assert "map_onoff_to_binary" in caplog.text
    caplog.clear()
    with caplog.at_level(logging.WARNING):
        _mapper([], overrides={})
    assert "map_onoff_to_binary" not in caplog.text


# ── thermostat detection ──────────────────────────────────────────────────────


def _sensor_with_params(roles: list[str], rtr: str | None, name: str = "Therm"):
    s = _sensor(name, 3, [_datapoint(r, 100 + i) for i, r in enumerate(roles)])
    s.parameters = {"activateRTR": rtr} if rtr else {}
    return s


@pytest.mark.parametrize(
    "roles, expect_climate",
    [
        (["Istwert", "Sollwert"], True),
        (["Istwert", "status@Sollwert"], True),
        (["Istwert", "Sollwert", "status@Sollwert"], True),
        (["Istwert"], False),
        (["Sollwert", "status@Sollwert"], False),
    ],
)
def test_rtr_sensor_needs_istwert_and_one_setpoint(roles, expect_climate):
    device = _device("Panel", sensors=[_sensor_with_params(roles, "1")])
    climates = _mapper([device]).get_entities_by_platform(Platform.CLIMATE)
    assert bool(climates) is expect_climate


def test_climate_name_falls_back_to_device_and_channel_when_sensor_has_no_name():
    device = _device("R718 Bad", sensors=[_sensor_with_params(["Istwert", "Sollwert"], "1", "")])
    (climate,) = _mapper([device]).get_entities_by_platform(Platform.CLIMATE)
    assert climate.name == "Ch3"  # "<device> Ch3" with the device-name prefix stripped
    named = _device("R718 Bad", sensors=[_sensor_with_params(["Istwert", "Sollwert"], "1", "Bad")])
    (climate,) = _mapper([named]).get_entities_by_platform(Platform.CLIMATE)
    assert climate.name == "Bad"


# ── skipped roles are reported correctly ──────────────────────────────────────


def test_intentionally_unmapped_roles_are_listed_as_known_in_debug_log(caplog):
    sensor = _sensor("Scene key", 1, [_datapoint("Scene", 1)])
    with caplog.at_level(logging.DEBUG):
        _mapper([_device("Dev", sensors=[sensor])])
    assert "intentionally unmapped" in caplog.text
    assert "{'Scene'}" in caplog.text
    caplog.clear()
    actuator = _actuator("Scene act", 1, [_datapoint("Scene", 1), _datapoint("ZentralAus", 2)])
    with caplog.at_level(logging.DEBUG):
        _mapper([_device("Dev", actuators=[actuator])])
    assert "'Scene'" in caplog.text and "'ZentralAus'" in caplog.text


# ── parser ────────────────────────────────────────────────────────────────────


async def _parse(tmp_path, xml: str):
    path = tmp_path / "t.lxp"
    path.write_text(xml, encoding="utf-8")
    return await LXPParser(path).parse()


@pytest.mark.parametrize(
    "attrs",
    [
        'address="4096" role=""',  # address but no role
        'address="" role="OnOff"',  # role but no address
        'address="x" role="OnOff"',  # not a number
    ],
)
@pytest.mark.asyncio
async def test_incomplete_datapoint_is_dropped_but_complete_neighbour_kept(tmp_path, attrs):
    xml = build_lxp(name="S4", app_id="1", kind="actuator", affected="1", roles=["OnOff"])
    xml = xml.replace("</actuator>", f"<datapoint {attrs} id='bad'/></actuator>")
    project = await _parse(tmp_path, xml)
    (act,) = project.devices[0].actuators
    assert [(d.role, d.address) for d in act.datapoints] == [("OnOff", 4096)]


@pytest.mark.parametrize(
    "raw, cleaned",
    [
        ("S16-2 S16-2 C9 Bad", "S16-2 C9 Bad"),
        ("A B A", "A B A"),
        ("A A A", "A"),
        ("", ""),
        ("Solo", "Solo"),
    ],
)
def test_clean_duplicate_names_only_merges_consecutive_repeats(raw, cleaned):
    assert LXPParser._clean_duplicate_names(raw) == cleaned


@pytest.mark.asyncio
async def test_use_case_parameter_is_read_and_other_parameters_do_not_change_it(tmp_path):
    base = build_lxp(name="S4", app_id="1", kind="actuator", affected="1", roles=["OnOff"])
    with_uc = base.replace(
        "<datapoint", '<parameter value="3" name="useCase" type="int"/><datapoint', 1
    )
    other = base.replace(
        "<datapoint", '<parameter value="3" name="other" type="int"/><datapoint', 1
    )
    assert (await _parse(tmp_path, with_uc)).devices[0].actuators[0].use_case == 3
    assert (await _parse(tmp_path, other)).devices[0].actuators[0].use_case == 0


@pytest.mark.asyncio
async def test_only_devices_with_neither_sensors_nor_actuators_are_reported_empty(tmp_path, caplog):
    xml = dedent("""\
        <?xml version="1.0" encoding="UTF-8"?>
        <project xmlns="http://www.theben.de/LUXORplug/2016/12" name="P"><devices>
          <device name="OnlyAct" appId="1" id="a"><actuator name="x" channel="1" affected="1">
            <datapoint address="1" role="OnOff" id="d1"/></actuator></device>
          <device name="OnlySen" appId="2" id="b"><sensor name="y" channel="1" affected="1">
            <datapoint address="2" role="Temperatur" id="d2"/></sensor></device>
          <device name="Empty" appId="3" id="c"/>
        </devices></project>
        """)
    # A datapoint-less device is normal (spare/unused hardware), so both the
    # per-device detail and the summary are informational. Asserting the count
    # proves that OnlyAct and OnlySen are not miscounted as empty.
    with caplog.at_level(logging.DEBUG):
        await _parse(tmp_path, xml)
    assert "1 device(s) without datapoints" in caplog.text
    assert "Device 'Empty'" in caplog.text
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]
