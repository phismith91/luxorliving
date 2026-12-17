"""Property tests from the 1.3.0 feature code review (setpoint limits, actuator overrides)."""

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from custom_components.luxor_living.climate import (
    DEFAULT_MAX_TEMP,
    DEFAULT_MIN_TEMP,
    setpoint_limits,
)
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
