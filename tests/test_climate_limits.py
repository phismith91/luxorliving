"""Setpoint limits of heating actuators come from the LXP min/max parameters (#282).

`minSollwert` / `maxSollwert` in the LXP are enum codes of the ETS parameter, not degrees.
Min: code 0..15 means 5..20 degrees C. Max: 3..8 means 20..25, 10 means 27, 13 means 30,
15 means 32.
"""

from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.const import Platform

from custom_components.luxor_living.climate import (
    DEFAULT_MAX_TEMP,
    DEFAULT_MIN_TEMP,
    LuxorClimate,
    setpoint_limits,
)
from custom_components.luxor_living.mapped_entity import MappedEntity


@pytest.mark.parametrize(
    ("min_code", "expected"), [("0", 5.0), ("1", 6.0), ("5", 10.0), ("15", 20.0)]
)
def test_min_code_is_five_plus_code(min_code, expected):
    assert setpoint_limits({"minSollwert": min_code, "maxSollwert": "15"})[0] == expected


@pytest.mark.parametrize(
    ("max_code", "expected"),
    [("3", 20.0), ("8", 25.0), ("10", 27.0), ("13", 30.0), ("15", 32.0)],
)
def test_max_code_table(max_code, expected):
    assert setpoint_limits({"minSollwert": "0", "maxSollwert": max_code})[1] == expected


def test_h6_default_codes_give_six_to_thirty_two_degrees():
    """Every H6/E1 channel in real projects exports min=1, max=15."""
    assert setpoint_limits({"minSollwert": "1", "maxSollwert": "15"}) == (6.0, 32.0)


@pytest.mark.parametrize(
    ("params", "expected"),
    [
        ({}, (5.0, 35.0)),
        ({"minSollwert": "99", "maxSollwert": "15"}, (5.0, 32.0)),  # unknown min code
        ({"minSollwert": "1", "maxSollwert": "9"}, (6.0, 35.0)),  # code 9 is not in the table
        ({"minSollwert": "x", "maxSollwert": "15"}, (5.0, 32.0)),  # not a number
        ({"minSollwert": None, "maxSollwert": "15"}, (5.0, 32.0)),
    ],
)
def test_missing_or_invalid_value_falls_back_to_its_default(params, expected):
    assert setpoint_limits(params) == expected


def test_one_valid_value_keeps_the_other_default():
    assert setpoint_limits({"minSollwert": "1"}) == (6.0, DEFAULT_MAX_TEMP)
    assert setpoint_limits({"maxSollwert": "15"}) == (DEFAULT_MIN_TEMP, 32.0)


def test_inverted_limits_fall_back_to_both_defaults():
    assert setpoint_limits({"minSollwert": "15", "maxSollwert": "3"}) == (
        DEFAULT_MIN_TEMP,
        DEFAULT_MAX_TEMP,
    )


def _entity(parameters, verified=True):
    mapped = MappedEntity(
        platform=Platform.CLIMATE,
        unique_id="u",
        name="Room",
        device_name="Test Device",
        device_id="dev_0",
        entity_type="climate",
        datapoints={"Istwert": 1, "Sollwert": 2},
        attributes={"setpoint_limits_verified": verified},
        parameters=parameters,
    )
    coordinator = MagicMock()
    coordinator.async_request_refresh = AsyncMock()
    return LuxorClimate(coordinator, MagicMock(), mapped, "entry")


def test_entity_uses_limits_from_parameters():
    entity = _entity({"minSollwert": "1", "maxSollwert": "15"})
    assert (entity.min_temp, entity.max_temp) == (6.0, 32.0)


def test_entity_without_parameters_keeps_default_range():
    entity = _entity({})
    assert (entity.min_temp, entity.max_temp) == (5.0, 35.0)


def test_mock_parameters_do_not_break_the_entity():
    entity = _entity(MagicMock())
    assert (entity.min_temp, entity.max_temp) == (5.0, 35.0)


def test_unverified_model_keeps_defaults_even_with_matching_codes():
    """An unknown actuator may encode the parameter differently, so its codes are not decoded."""
    entity = _entity({"minSollwert": "1", "maxSollwert": "15"}, verified=False)
    assert (entity.min_temp, entity.max_temp) == (5.0, 35.0)
