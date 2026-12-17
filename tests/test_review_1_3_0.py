"""Property tests from the 1.3.0 feature code review (setpoint limits, actuator overrides)."""

from unittest.mock import MagicMock

import pytest
from homeassistant.const import Platform
from homeassistant.helpers import entity_registry as er
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.luxor_living import (
    _async_remove_stale_light_switch_entries,
)
from custom_components.luxor_living.climate import (
    DEFAULT_MAX_TEMP,
    DEFAULT_MIN_TEMP,
    setpoint_limits,
)
from custom_components.luxor_living.const import DOMAIN
from custom_components.luxor_living.mapped_entity import MappedEntity
from custom_components.luxor_living.override_handler import OverrideHandler

scalars = st.one_of(
    st.none(),
    st.booleans(),
    st.integers(),
    st.floats(allow_nan=True, allow_infinity=True),
    st.text(max_size=8),
)
values = st.recursive(
    scalars,
    lambda inner: st.one_of(
        st.lists(inner, max_size=3), st.dictionaries(st.text(max_size=6), inner, max_size=3)
    ),
    max_leaves=8,
)
parameters = st.one_of(
    values,
    st.fixed_dictionaries(
        {"minSollwert": values, "maxSollwert": values}, optional={"other": values}
    ),
    st.fixed_dictionaries(
        {
            "minSollwert": st.integers(-5, 20).map(str),
            "maxSollwert": st.integers(0, 20).map(str),
        }
    ),
)


@given(parameters)
def test_setpoint_limits_always_a_valid_range(params):
    low, high = setpoint_limits(params)
    assert DEFAULT_MIN_TEMP <= low < high <= DEFAULT_MAX_TEMP


def test_setpoint_limits_default_when_min_above_max():
    # min code 15 = 20 degrees, max code 3 = 20 degrees: contradicting
    assert setpoint_limits({"minSollwert": "15", "maxSollwert": "3"}) == (5.0, 35.0)


@settings(suppress_health_check=[HealthCheck.too_slow])
@given(
    values, st.one_of(st.none(), st.integers(-3, 40), st.text(max_size=4)), st.integers(0, 70000)
)
def test_override_lookup_never_raises(actuators, channel, address):
    handler = OverrideHandler({"actuators": actuators})
    handler.get_actuator_override("dev", "name", channel, address)
    handler.log_unmatched_actuator_overrides()


@given(st.lists(st.integers(1, 20), min_size=1, max_size=6, unique=True), st.integers(0, 25))
def test_override_matches_exactly_the_entry_for_its_channel(user_channels, lxp_channel):
    entries = [
        {"device_id": "dev", "channel": n, "platform": "switch", "name": f"c{n}"}
        for n in user_channels
    ]
    result = OverrideHandler({"actuators": entries}).get_actuator_override(
        "dev", "name", lxp_channel, 4096
    )
    if lxp_channel + 1 in user_channels:
        assert result["name"] == f"c{lxp_channel + 1}"
    else:
        assert result is None


@pytest.mark.parametrize("name", [""])  # the LXP parser gives "" for a missing name, never None
def test_device_id_entry_does_not_match_a_device_without_name(name):
    handler = OverrideHandler(
        {"actuators": [{"device_id": "dev", "channel": 1, "platform": "switch"}]}
    )
    assert handler.get_actuator_override("other", name, 0, 4096) is None


@pytest.mark.parametrize("value", [float("inf"), float("-inf"), 1e400])
def test_setpoint_limits_survives_a_float_that_is_not_an_integer(value):
    assert setpoint_limits({"minSollwert": value, "maxSollwert": 15}) == (5.0, 32.0)


# ── stale registry cleanup against the real entity registry ──


def _mapper(platform: Platform, unique_id: str = "dev_0_4096"):
    entity = MappedEntity(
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
    mapper = MagicMock()
    mapper.get_entities_by_platform.side_effect = lambda p: [entity] if p == platform else []
    return mapper


async def test_cleanup_only_touches_this_config_entry(hass):
    own = MockConfigEntry(domain=DOMAIN)
    other = MockConfigEntry(domain=DOMAIN)
    own.add_to_hass(hass)
    other.add_to_hass(hass)
    registry = er.async_get(hass)
    registry.async_get_or_create("light", DOMAIN, "dev_0_4096", config_entry=own)
    registry.async_get_or_create("light", DOMAIN, "dev_0_4096_b", config_entry=other)
    removed = await _async_remove_stale_light_switch_entries(hass, own, _mapper(Platform.SWITCH))
    assert removed == 1
    assert registry.async_get_entity_id("light", DOMAIN, "dev_0_4096") is None
    assert registry.async_get_entity_id("light", DOMAIN, "dev_0_4096_b") is not None


async def test_cleanup_is_idempotent_and_keeps_the_target(hass):
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    registry = er.async_get(hass)
    registry.async_get_or_create("light", DOMAIN, "dev_0_4096", config_entry=entry)
    switch = registry.async_get_or_create(
        "switch", DOMAIN, "dev_0_4096", config_entry=entry, suggested_object_id="socket"
    )
    mapper = _mapper(Platform.SWITCH)
    assert await _async_remove_stale_light_switch_entries(hass, entry, mapper) == 1
    assert await _async_remove_stale_light_switch_entries(hass, entry, mapper) == 0
    assert registry.async_get(switch.entity_id) is not None


class LoadedBroken(dict):
    failed = True


async def test_cleanup_keeps_the_other_domain_when_the_overrides_could_not_be_trusted(hass):
    """A broken overrides file must not delete the entities a user declared (review D1)."""
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    registry = er.async_get(hass)
    registry.async_get_or_create("switch", DOMAIN, "dev_0_4096", config_entry=entry)
    mapper = _mapper(Platform.LIGHT)
    mapper.override_handler = OverrideHandler(LoadedBroken())
    removed = await _async_remove_stale_light_switch_entries(hass, entry, mapper)
    assert removed == 0
    assert registry.async_get_entity_id("switch", DOMAIN, "dev_0_4096") is not None


# ── trust flag, text fields and mutation survivors ──
from pathlib import Path  # noqa: E402

from custom_components.luxor_living.overrides import load_overrides  # noqa: E402


@pytest.mark.parametrize(
    ("text", "failed"),
    [
        ("actuators:\n\t- x", True),  # tab: YAML syntax error
        ("- just\n- a list\n", True),
        ("", False),  # an emptied file is no overrides
        ("sensors: []\n", False),
    ],
)
def test_load_overrides_flags_an_unusable_file(tmp_path: Path, text, failed):
    (tmp_path / "luxor_living_overrides.yaml").write_text(text, encoding="utf-8")
    result = load_overrides(tmp_path)
    assert result == {} or "sensors" in result
    assert result.failed is failed


def test_without_a_file_the_overrides_are_trusted(tmp_path: Path):
    assert load_overrides(tmp_path).failed is False


@pytest.mark.parametrize(
    "actuators",
    [
        {"not": "a list"},
        [{"device_id": "d", "channel": 1, "platform": "Switch"}],  # typo in platform
        [{"device_id": "d", "channel": 0, "platform": "switch"}],
        ["text"],
    ],
)
def test_a_bad_actuators_section_makes_the_handler_untrusted(actuators):
    assert OverrideHandler({"actuators": actuators}).trusted is False


def test_a_good_or_missing_actuators_section_is_trusted():
    assert OverrideHandler({}).trusted is True
    good = [{"device_id": "d", "channel": 1, "platform": "switch"}]
    assert OverrideHandler({"actuators": good}).trusted is True


def test_text_fields_must_be_text(caplog):
    entry = {"address": 4096, "platform": "switch", "name": 2, "icon": True}
    result = OverrideHandler({"actuators": [entry]}).get_actuator_override("d", "n", 0, 4096)
    assert result["name"] is None and result["icon"] is None
    assert "must be text" in caplog.text


def test_icon_and_name_pass_through():
    entry = {"address": 4096, "platform": "switch", "name": "Socket", "icon": "mdi:power-socket"}
    result = OverrideHandler({"actuators": [entry]}).get_actuator_override("d", "n", 0, 4096)
    assert (result["name"], result["icon"]) == ("Socket", "mdi:power-socket")


def test_a_bad_entry_warns_once_not_per_channel(caplog):
    handler = OverrideHandler({"actuators": [{"platform": "fan", "address": 4096}]})
    for channel in range(5):
        handler.get_actuator_override("d", "n", channel, 4096)
    assert caplog.text.count("unsupported platform") == 1


@pytest.mark.parametrize(
    ("address", "valid"),
    [("31/7/255", True), ("32/0/0", False), ("0/8/0", False), ("0/0/256", False), ("0/0/0", True)],
)
def test_group_address_bounds(address, valid):
    handler = OverrideHandler({"actuators": [{"address": address, "platform": "switch"}]})
    assert len(handler._validated_actuator_entries()) == int(valid)


@pytest.mark.parametrize(
    ("min_code", "expected"),
    [("0", (5.0, 32.0)), ("1", (6.0, 32.0)), ("15", (20.0, 32.0)), ("16", (5.0, 32.0))],
)
def test_setpoint_min_code_bounds(min_code, expected):
    assert setpoint_limits({"minSollwert": min_code, "maxSollwert": "15"}) == expected
