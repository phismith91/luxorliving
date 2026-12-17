"""Tests for OverrideHandler module (TDD approach)."""

import pytest
from homeassistant.const import Platform

from custom_components.luxor_living.override_handler import OverrideHandler


class TestOverrideHandlerCreation:
    """Test OverrideHandler creation and initialization."""

    def test_create_handler_with_empty_overrides(self):
        """OverrideHandler initializes with empty overrides."""
        handler = OverrideHandler({})
        assert handler is not None

    def test_create_handler_with_sensors_overrides(self):
        """OverrideHandler initializes with sensor overrides."""
        overrides = {"sensors": [{"role": "Temperature", "address": "1/2/3"}]}
        handler = OverrideHandler(overrides)
        assert handler is not None


class TestSensorOverrides:
    """Test sensor override application."""

    def test_apply_overrides_creates_sensor_entity(self):
        """Override creates new sensor entity with correct attributes."""
        overrides = {
            "sensors": [
                {
                    "role": "Temperature",
                    "address": "1/2/3",
                    "name": "Custom Temp Sensor",
                    "device_name": "Custom Device",
                    "device_id": "custom_device_1",
                }
            ]
        }
        handler = OverrideHandler(overrides)
        entities = []

        handler.apply_overrides(entities)

        assert len(entities) == 1
        entity = entities[0]
        assert entity.platform == Platform.SENSOR
        assert entity.name == "Custom Temp Sensor"
        assert entity.device_name == "Custom Device"
        assert entity.device_id == "custom_device_1"
        assert entity.entity_type == "temperature"

    def test_apply_overrides_uses_default_device_name(self):
        """Override without device_name uses default 'Overrides'."""
        overrides = {"sensors": [{"role": "Temperature", "address": "1/2/3", "name": "Temp"}]}
        handler = OverrideHandler(overrides)
        entities = []

        handler.apply_overrides(entities)

        assert entities[0].device_name == "Overrides"
        assert entities[0].device_id == "overrides"

    def test_apply_overrides_with_custom_unit(self):
        """Override with custom unit overrides default mapping."""
        overrides = {
            "sensors": [
                {
                    "role": "Temperature",
                    "address": "1/2/3",
                    "name": "Fahrenheit Temp",
                    "unit": "°F",
                }
            ]
        }
        handler = OverrideHandler(overrides)
        entities = []

        handler.apply_overrides(entities)

        assert entities[0].attributes["unit_of_measurement"] == "°F"

    def test_apply_overrides_with_custom_device_class(self):
        """Override with custom device_class overrides default mapping."""
        overrides = {
            "sensors": [
                {
                    "role": "Temperature",
                    "address": "1/2/3",
                    "name": "Custom Temp",
                    "device_class": "custom_class",
                }
            ]
        }
        handler = OverrideHandler(overrides)
        entities = []

        handler.apply_overrides(entities)

        assert entities[0].attributes["device_class"] == "custom_class"

    def test_apply_overrides_with_integer_address(self):
        """Override with integer address creates valid entity."""
        overrides = {"sensors": [{"role": "Temperature", "address": 2563, "name": "Temp"}]}
        handler = OverrideHandler(overrides)
        entities = []

        handler.apply_overrides(entities)

        assert len(entities) == 1
        assert entities[0].datapoints["Temperature"] == 2563

    def test_apply_overrides_skips_invalid_address(self):
        """Override with invalid address is skipped."""
        overrides = {
            "sensors": [{"role": "Temperature", "address": "invalid/address", "name": "Temp"}]
        }
        handler = OverrideHandler(overrides)
        entities = []

        handler.apply_overrides(entities)

        assert len(entities) == 0

    def test_apply_overrides_skips_missing_role(self):
        """Override without role is skipped."""
        overrides = {"sensors": [{"address": "1/2/3", "name": "Temp"}]}
        handler = OverrideHandler(overrides)
        entities = []

        handler.apply_overrides(entities)

        assert len(entities) == 0

    def test_apply_overrides_skips_missing_address(self):
        """Override without address is skipped."""
        overrides = {"sensors": [{"role": "Temperature", "name": "Temp"}]}
        handler = OverrideHandler(overrides)
        entities = []

        handler.apply_overrides(entities)

        assert len(entities) == 0

    def test_apply_overrides_handles_multiple_sensors(self):
        """Multiple overrides create multiple entities."""
        overrides = {
            "sensors": [
                {"role": "Temperature", "address": "1/2/3", "name": "Temp 1"},
                {"role": "Humidity", "address": "1/2/4", "name": "Humidity 1"},
                {"role": "Brightness", "address": "1/2/5", "name": "Brightness 1"},
            ]
        }
        handler = OverrideHandler(overrides)
        entities = []

        handler.apply_overrides(entities)

        assert len(entities) == 3
        assert entities[0].name == "Temp 1"
        assert entities[1].name == "Humidity 1"
        assert entities[2].name == "Brightness 1"


class TestAddressNormalization:
    """Test address normalization helper."""

    def test_normalize_address_with_string_format(self):
        """GA string '1/2/3' is normalized to integer."""
        handler = OverrideHandler({})

        result = handler._normalize_address("1/2/3")

        # 1/2/3 -> (1 << 11) | (2 << 8) | 3 = 2048 + 512 + 3 = 2563
        assert result == 2563

    def test_normalize_address_with_integer(self):
        """Integer address is returned as-is."""
        handler = OverrideHandler({})

        result = handler._normalize_address(2563)

        assert result == 2563

    def test_normalize_address_with_decimal_string(self):
        """Decimal string is converted to integer."""
        handler = OverrideHandler({})

        result = handler._normalize_address("2563")

        assert result == 2563

    def test_normalize_address_with_invalid_ga(self):
        """Invalid GA string returns None."""
        handler = OverrideHandler({})

        result = handler._normalize_address("1/2")

        assert result is None

    def test_normalize_address_with_non_numeric(self):
        """Non-numeric string returns None."""
        handler = OverrideHandler({})

        result = handler._normalize_address("invalid")

        assert result is None


class TestExceptionHandling:
    """Test error handling in override processing."""

    def test_apply_overrides_continues_on_error(self):
        """Override processing continues even if one override fails."""
        overrides = {
            "sensors": [
                {"role": "Temperature", "address": "1/2/3", "name": "Valid"},
                {"role": "Temperature", "address": None, "name": "Invalid"},  # Will fail
                {"role": "Humidity", "address": "1/2/4", "name": "Also Valid"},
            ]
        }
        handler = OverrideHandler(overrides)
        entities = []

        handler.apply_overrides(entities)

        # Only valid overrides are applied
        assert len(entities) == 2
        assert entities[0].name == "Valid"
        assert entities[1].name == "Also Valid"


class TestOverrideHandlerMutationTargets:
    """Smoke tests targeting the lone surviving mutant in OverrideHandler."""

    @pytest.mark.smoke
    def test_overrides_stored_on_init(self):
        """Kill mutmut_1: self._overrides = None.

        The constructor must store the provided overrides dict, not None.
        """
        from custom_components.luxor_living.override_handler import OverrideHandler

        overrides = {"sensors": [{"address": "1/2/3", "name": "Test"}]}
        handler = OverrideHandler(overrides)

        assert handler._overrides is not None
        assert handler._overrides is overrides


class TestActuatorOverrides:
    """Lookup of the `actuators:` section (#254)."""

    @staticmethod
    def _handler(*entries):
        return OverrideHandler({"actuators": list(entries)})

    def test_matches_by_device_id_and_channel(self):
        handler = self._handler(
            {"device_id": "dev_0", "channel": 1, "platform": "switch", "device_class": "outlet"}
        )
        result = handler.get_actuator_override("dev_0", "Test Device", 0, 4096)
        assert result["platform"] == "switch"
        assert result["device_class"] == "outlet"

    def test_matches_by_device_name_and_channel(self):
        handler = self._handler({"device_name": "Test Device", "channel": 2, "platform": "switch"})
        assert handler.get_actuator_override("dev_0", "Test Device", 1, 4096)["platform"] == (
            "switch"
        )
        assert handler.get_actuator_override("dev_0", "Test Device", 2, 4096) is None

    @pytest.mark.parametrize("address", ["1/2/3", 2563, "2563"])
    def test_matches_by_address_string_and_int(self, address):
        handler = self._handler({"address": address, "platform": "switch"})
        assert handler.get_actuator_override("dev_0", "Test Device", 1, 2563) is not None
        assert handler.get_actuator_override("dev_0", "Test Device", 1, 2564) is None

    def test_channel_string_matches_int(self):
        handler = self._handler({"device_id": "dev_0", "channel": "1", "platform": "switch"})
        assert handler.get_actuator_override("dev_0", "Test Device", 0, 4096) is not None
        assert handler.get_actuator_override("dev_0", "Test Device", "0", 4096) is not None

    def test_channel_counts_from_one_like_luxorplug(self):
        """The LXP numbers channels from 0, LUXORplug and the device label from 1."""
        handler = self._handler({"device_id": "dev_0", "channel": 1, "platform": "switch"})
        assert handler.get_actuator_override("dev_0", "n", 0, 4096) is not None
        assert handler.get_actuator_override("dev_0", "n", 1, 4096) is None

    @pytest.mark.parametrize("channel", [None, "", "x"])
    def test_channel_without_number_matches_no_entry(self, channel):
        handler = self._handler({"device_id": "dev_0", "channel": 1, "platform": "switch"})
        assert handler.get_actuator_override("dev_0", "n", channel, 4096) is None

    def test_channel_zero_is_rejected_with_hint(self, caplog):
        handler = self._handler({"device_id": "dev_0", "channel": 0, "platform": "switch"})
        assert handler.get_actuator_override("dev_0", "n", 0, 4096) is None
        assert "from 1" in caplog.text

    def test_first_matching_entry_wins(self):
        handler = self._handler(
            {"address": 4096, "platform": "switch", "name": "First"},
            {"address": 4096, "platform": "light", "name": "Second"},
        )
        assert handler.get_actuator_override("d", "n", 1, 4096)["name"] == "First"

    def test_unknown_platform_is_ignored_with_warning(self, caplog):
        handler = self._handler({"address": 4096, "platform": "fan"})
        assert handler.get_actuator_override("d", "n", 1, 4096) is None
        assert "fan" in caplog.text

    def test_entry_without_address_or_device_channel_is_ignored(self, caplog):
        handler = self._handler(
            {"platform": "switch"}, {"device_id": "dev_0", "platform": "switch"}
        )
        assert handler.get_actuator_override("dev_0", "n", 1, 4096) is None
        assert "actuators" in caplog.text

    def test_device_class_ignored_for_light_platform(self):
        handler = self._handler({"address": 4096, "platform": "light", "device_class": "outlet"})
        assert handler.get_actuator_override("d", "n", 1, 4096)["device_class"] is None

    def test_invalid_device_class_falls_back_to_none_with_warning(self, caplog):
        handler = self._handler({"address": 4096, "platform": "switch", "device_class": "toaster"})
        assert handler.get_actuator_override("d", "n", 1, 4096)["device_class"] is None
        assert "toaster" in caplog.text

    @pytest.mark.parametrize("section", [{"a": 1}, "x", 5])
    def test_actuators_not_a_list_is_ignored(self, section, caplog):
        handler = OverrideHandler({"actuators": section})
        assert handler.get_actuator_override("d", "n", 1, 4096) is None
        assert "actuators" in caplog.text

    def test_unmatched_entry_is_logged(self, caplog):
        handler = self._handler({"address": 4096, "platform": "switch"})
        handler.get_actuator_override("d", "n", 1, 9999)
        handler.log_unmatched_actuator_overrides()
        assert "matched no actuator" in caplog.text

    def test_matched_entry_is_not_logged_as_unmatched(self, caplog):
        handler = self._handler({"address": 4096, "platform": "switch"})
        handler.get_actuator_override("d", "n", 1, 4096)
        handler.log_unmatched_actuator_overrides()
        assert "matched no actuator" not in caplog.text


class TestActuatorAddressRanges:
    """An out-of-range address must not wrap onto another channel (#254 review)."""

    @pytest.mark.parametrize("address", ["1/2/259", "32/0/0", "1/8/0", "-1/0/0", "1/2", -1, 65536])
    def test_out_of_range_address_entry_is_ignored(self, address, caplog):
        handler = OverrideHandler({"actuators": [{"address": address, "platform": "switch"}]})
        # 1/2/259 would wrap to 1/3/3 = 2819 without a range check
        assert handler.get_actuator_override("d", "n", 1, 2819) is None
        assert "address" in caplog.text

    def test_bad_address_is_not_rescued_by_device_and_channel(self):
        handler = OverrideHandler(
            {
                "actuators": [
                    {"address": "1/2/259", "device_id": "dev_0", "channel": 1, "platform": "switch"}
                ]
            }
        )
        assert handler.get_actuator_override("dev_0", "n", 1, 4096) is None

    @pytest.mark.parametrize(
        ("address", "expected"), [("0/0/0", 0), ("31/7/255", 65535), (65535, 65535)]
    )
    def test_boundary_addresses_are_valid(self, address, expected):
        handler = OverrideHandler({"actuators": [{"address": address, "platform": "switch"}]})
        assert handler.get_actuator_override("d", "n", 1, expected) is not None


def test_actuator_entry_that_is_not_a_mapping_is_ignored(caplog):
    handler = OverrideHandler({"actuators": ["switch", 5, None]})
    assert handler.get_actuator_override("d", "n", 1, 4096) is None
    assert "not a mapping" in caplog.text
