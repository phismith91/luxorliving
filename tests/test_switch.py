"""Tests for the LUXORliving switch platform (#254)."""

from unittest.mock import AsyncMock, Mock, patch

import pytest
from homeassistant.components.switch import SwitchDeviceClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.exceptions import HomeAssistantError

from custom_components.luxor_living.coordinator import LuxorLivingCoordinator
from custom_components.luxor_living.knx_gateway import LuxorKNXGateway
from custom_components.luxor_living.switch import LuxorLivingSwitch


@pytest.fixture
def coordinator():
    coordinator = Mock(spec=LuxorLivingCoordinator)
    coordinator.last_update_success = True
    coordinator.async_add_listener = Mock(return_value=lambda: None)
    return coordinator


@pytest.fixture
def config_entry():
    entry = Mock(spec=ConfigEntry)
    entry.entry_id = "test_entry_id"
    return entry


@pytest.fixture
def gateway():
    gateway = Mock(spec=LuxorKNXGateway)
    gateway.async_send_telegram = AsyncMock(return_value=True)
    gateway.async_read_group_address = AsyncMock(return_value=True)
    gateway.register_listener = Mock()
    gateway.unregister_listener = Mock()
    gateway._connected = True
    gateway.connected = True
    gateway.simulation_mode = False
    return gateway


def _mapped(datapoints=None, attributes=None):
    entity = Mock()
    entity.unique_id = "test_switch_001"
    entity.name = "Utility Socket"
    entity.device_id = "device_001"
    entity.device_name = "Test Device"
    entity.entity_type = "switch"
    entity.datapoints = datapoints or {"OnOff": "1/2/3", "StatusOnOff": "1/2/4"}
    entity.attributes = attributes if attributes is not None else {}
    return entity


def _switch(coordinator, config_entry, gateway, **kwargs):
    entity = LuxorLivingSwitch(coordinator, config_entry, _mapped(**kwargs), gateway)
    entity.async_write_ha_state = Mock()
    return entity


class TestAddresses:
    def test_control_and_status_addresses(self, coordinator, config_entry, gateway):
        entity = _switch(coordinator, config_entry, gateway)
        assert entity._address_on == "1/2/3"
        assert entity._address_status == "1/2/4"
        assert entity.is_on is False
        assert gateway.register_listener.call_count == 0

    def test_alternative_role_names(self, coordinator, config_entry, gateway):
        entity = _switch(
            coordinator,
            config_entry,
            gateway,
            datapoints={"SchaltenOnOff": "1/2/3", "status@OnOff": "1/2/4"},
        )
        assert entity._address_on == "1/2/3"
        assert entity._address_status == "1/2/4"


class TestCommands:
    async def test_turn_on_sends_true_and_sets_state(self, coordinator, config_entry, gateway):
        entity = _switch(coordinator, config_entry, gateway)
        await entity.async_turn_on()
        gateway.async_send_telegram.assert_awaited_once_with("1/2/3", True, "binary")
        assert entity.is_on is True

    async def test_turn_off_sends_false(self, coordinator, config_entry, gateway):
        entity = _switch(coordinator, config_entry, gateway)
        entity._attr_is_on = True
        await entity.async_turn_off()
        gateway.async_send_telegram.assert_awaited_once_with("1/2/3", False, "binary")
        assert entity.is_on is False

    async def test_failed_send_keeps_state(self, coordinator, config_entry, gateway):
        gateway.async_send_telegram.return_value = False
        entity = _switch(coordinator, config_entry, gateway)
        await entity.async_turn_on()
        assert entity.is_on is False

    async def test_rate_limit_blocks_sixth_command_in_one_second(
        self, coordinator, config_entry, gateway
    ):
        entity = _switch(coordinator, config_entry, gateway)
        for _ in range(6):
            await entity.async_turn_on()
        assert gateway.async_send_telegram.await_count == 5

    async def test_unavailable_raises(self, coordinator, config_entry, gateway):
        gateway.connected = False
        config_entry.runtime_data = Mock(knx_gateway=gateway)
        entity = _switch(coordinator, config_entry, gateway)
        with pytest.raises(HomeAssistantError):
            await entity.async_turn_on()


class TestState:
    def test_telegram_on_status_address_updates_state(self, coordinator, config_entry, gateway):
        entity = _switch(coordinator, config_entry, gateway)
        entity._handle_knx_update("1/2/4", True)
        assert entity.is_on is True
        entity._handle_knx_update("1/2/4", False)
        assert entity.is_on is False

    def test_telegram_on_other_address_is_ignored(self, coordinator, config_entry, gateway):
        entity = _switch(coordinator, config_entry, gateway)
        entity._handle_knx_update("9/9/9", True)
        assert entity.is_on is False

    async def test_initial_read_uses_status_address(self, coordinator, config_entry, gateway):
        entity = _switch(coordinator, config_entry, gateway)
        await entity.async_added_to_hass()
        gateway.async_read_group_address.assert_awaited_once_with("1/2/4", is_initial=True)
        assert gateway.register_listener.call_count == 2

    async def test_listeners_removed_on_remove(self, coordinator, config_entry, gateway):
        entity = _switch(coordinator, config_entry, gateway)
        await entity.async_will_remove_from_hass()
        assert gateway.unregister_listener.call_count == 2


class TestAttributes:
    def test_device_class_from_attributes(self, coordinator, config_entry, gateway):
        entity = _switch(
            coordinator,
            config_entry,
            gateway,
            attributes={"device_class": "outlet", "icon": "mdi:power-socket"},
        )
        assert entity.device_class == SwitchDeviceClass.OUTLET
        assert entity.icon == "mdi:power-socket"

    def test_unknown_device_class_is_ignored(self, coordinator, config_entry, gateway):
        entity = _switch(coordinator, config_entry, gateway, attributes={"device_class": "toaster"})
        assert entity.device_class is None

    def test_missing_attributes_are_fine(self, coordinator, config_entry, gateway):
        entity = _switch(coordinator, config_entry, gateway, attributes={})
        assert entity.device_class is None


class TestSetupAndConnection:
    async def test_setup_entry_adds_one_entity_per_mapped_switch(
        self, coordinator, config_entry, gateway
    ):
        from custom_components.luxor_living.switch import async_setup_entry

        mapper = Mock()
        mapper.get_entities_by_platform.return_value = [_mapped(), _mapped()]
        config_entry.runtime_data = Mock(
            mapper=mapper, coordinator=coordinator, knx_gateway=gateway
        )
        add = Mock()
        await async_setup_entry(Mock(), config_entry, add)
        assert len(add.call_args.args[0]) == 2

    async def test_setup_entry_without_mapper_adds_nothing(
        self, coordinator, config_entry, gateway
    ):
        from custom_components.luxor_living.switch import async_setup_entry

        config_entry.runtime_data = Mock(mapper=None, coordinator=coordinator, knx_gateway=gateway)
        add = Mock()
        await async_setup_entry(Mock(), config_entry, add)
        add.assert_not_called()

    async def test_setup_entry_without_switches_adds_nothing(
        self, coordinator, config_entry, gateway
    ):
        from custom_components.luxor_living.switch import async_setup_entry

        mapper = Mock()
        mapper.get_entities_by_platform.return_value = []
        config_entry.runtime_data = Mock(
            mapper=mapper, coordinator=coordinator, knx_gateway=gateway
        )
        add = Mock()
        await async_setup_entry(Mock(), config_entry, add)
        add.assert_not_called()

    async def test_waits_for_connection_then_reads(self, coordinator, config_entry, gateway):
        gateway._connected = False
        entity = _switch(coordinator, config_entry, gateway)

        async def connect(_):
            gateway._connected = True

        with patch("custom_components.luxor_living.switch.asyncio.sleep", connect):
            await entity.async_added_to_hass()
        gateway.async_read_group_address.assert_awaited_once()

    async def test_never_connected_skips_initial_read(self, coordinator, config_entry, gateway):
        gateway._connected = False
        entity = _switch(coordinator, config_entry, gateway)
        with patch("custom_components.luxor_living.switch.asyncio.sleep", AsyncMock()):
            await entity.async_added_to_hass()
        gateway.async_read_group_address.assert_not_awaited()

    async def test_no_address_means_no_read(self, coordinator, config_entry, gateway):
        entity = _switch(coordinator, config_entry, gateway, datapoints={"Other": "1/2/3"})
        await entity.async_added_to_hass()
        gateway.async_read_group_address.assert_not_awaited()
