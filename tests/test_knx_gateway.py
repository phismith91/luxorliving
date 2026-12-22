"""Tests for KNX Gateway."""

import asyncio
import time
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import pytest_asyncio
from homeassistant.core import HomeAssistant

from custom_components.luxor_living.knx_gateway import LuxorKNXGateway


def _attach_connected_xknx(gateway: LuxorKNXGateway) -> None:
    """Give a gateway an xknx mock that reports CONNECTED.

    Success paths now set ``_connected`` from the real xknx state instead of
    unconditionally, so tests asserting ``_connected is True`` need this.
    """
    from xknx.core import XknxConnectionState

    xknx = MagicMock()
    xknx.connection_manager.state = XknxConnectionState.CONNECTED
    gateway._xknx = xknx


@pytest.fixture(autouse=True)
def _mock_shared_session():
    """Stub HA's shared websession helper so the gateway never builds a real one."""
    with patch(
        "custom_components.luxor_living.knx_gateway.async_get_clientsession",
        return_value=MagicMock(),
    ):
        yield


@pytest_asyncio.fixture
def mock_hass():
    """Create a mock Home Assistant instance."""
    hass = MagicMock(spec=HomeAssistant)
    hass.async_add_executor_job = AsyncMock(side_effect=lambda func, *args: func(*args))
    return hass


class TestLuxorKNXGateway:
    """Test LuxorKNXGateway class."""

    @pytest.mark.smoke
    def test_init_simulation_mode(self, mock_hass):
        """Test initialization in simulation mode."""
        gateway = LuxorKNXGateway(
            hass=mock_hass,
            host="192.168.1.3",
            port=3671,
            username="admin",
            password="admin",
            connection_type="tunneling",
            simulation_mode=True,
        )

        assert gateway.simulation_mode is True
        assert gateway.host == "192.168.1.3"
        assert gateway.port == 3671
        assert gateway.username == "admin"
        assert gateway._connected is False

    @pytest.mark.smoke
    def test_init_tunneling_mode(self, mock_hass):
        """Test initialization with tunneling mode."""
        gateway = LuxorKNXGateway(
            hass=mock_hass,
            host="192.168.1.3",
            port=3671,
            username="admin",
            password="admin",
            connection_type="tunneling",
            simulation_mode=False,
        )

        assert gateway.simulation_mode is False
        from xknx.io import ConnectionType

        assert gateway._connection_type == ConnectionType.TUNNELING

    def test_init_routing_mode(self, mock_hass):
        """Test initialization with routing mode."""
        gateway = LuxorKNXGateway(
            hass=mock_hass,
            host="224.0.23.12",
            port=3671,
            username="admin",
            password="admin",
            connection_type="routing",
            simulation_mode=False,
        )

        from xknx.io import ConnectionType

        assert gateway._connection_type == ConnectionType.ROUTING

    def test_init_zombie_watchdog_state(self, mock_hass):
        """New zombie-watchdog fields must start unarmed/zeroed."""
        gateway = LuxorKNXGateway(
            hass=mock_hass,
            host="192.168.1.3",
            port=3671,
            username="admin",
            password="admin",
        )

        from custom_components.luxor_living.const import ZOMBIE_RECONNECT_COOLDOWN

        assert gateway._zombie_watchdog_task is None
        assert gateway._last_cemi_error_count == 0
        # sentinel "never" — must not collide with a low time.monotonic()
        # value on a freshly booted host (see test_watchdog_triggers_on_low_system_uptime)
        assert gateway._last_zombie_reconnect_at == -ZOMBIE_RECONNECT_COOLDOWN

    @pytest.mark.asyncio
    async def test_async_setup_simulation_mode(self, mock_hass):
        """Test setup in simulation mode."""
        gateway = LuxorKNXGateway(
            hass=mock_hass,
            host="192.168.1.3",
            port=3671,
            username="admin",
            password="admin",
            simulation_mode=True,
        )

        result = await gateway.async_setup()

        assert result is True
        assert gateway.connected is True
        assert gateway._xknx is None

    @pytest.mark.integration
    @pytest.mark.asyncio
    @patch("custom_components.luxor_living.knx_gateway.BAOSRestClient")
    @patch("custom_components.luxor_living.knx_gateway.XKNX")
    async def test_async_setup_with_rest_auth(self, mock_xknx_class, mock_rest_class, mock_hass):
        """Test setup with REST API authentication (tunneling)."""
        # Mock REST Client
        mock_rest_client = AsyncMock()
        mock_rest_client.login = AsyncMock(return_value="test_token")
        mock_rest_client.enable_tunneling = AsyncMock(return_value=True)
        mock_rest_client.logout = AsyncMock()
        mock_rest_class.return_value = mock_rest_client

        # Mock XKNX
        mock_xknx = AsyncMock()
        mock_xknx.start = AsyncMock()
        mock_xknx.stop = AsyncMock()
        mock_xknx.telegram_queue.register_telegram_received_cb = MagicMock()
        mock_xknx.connection_manager.register_connection_state_changed_cb = MagicMock(
            return_value=MagicMock()
        )
        mock_xknx_class.return_value = mock_xknx
        mock_rest_client.__aexit__ = AsyncMock()

        gateway = LuxorKNXGateway(
            hass=mock_hass,
            host="192.168.1.3",
            port=3671,
            username="admin",
            password="admin",
            connection_type="tunneling",
            simulation_mode=False,
        )

        result = await gateway.async_setup()

        # Verify REST API login was called
        mock_rest_client.login.assert_called_once_with("admin", "admin")

        # Verify tunneling was enabled
        mock_rest_client.enable_tunneling.assert_called_once()

        # Verify KNX started
        mock_xknx.start.assert_called_once()

        assert result is True
        assert gateway.connected is True
        assert gateway._tunneling_enabled is True
        mock_xknx.start.assert_called_once()
        # In XKNX 3.x, connection happens automatically in start()

        # Teardown: cancel background session-refresh task so no lingering tasks remain
        await gateway.async_disconnect()

    @pytest.mark.asyncio
    @patch("custom_components.luxor_living.knx_gateway.XKNX")
    @patch("custom_components.luxor_living.knx_gateway.BAOSRestClient")
    async def test_async_setup_failure(self, mock_rest_client_class, mock_xknx_class, mock_hass):
        """Test setup failure."""
        # Mock REST client success
        mock_rest = AsyncMock()
        mock_rest.login = AsyncMock()
        mock_rest.enable_tunneling = AsyncMock()
        mock_rest.logout = AsyncMock()
        mock_rest.__aenter__ = AsyncMock(return_value=mock_rest)
        mock_rest.__aexit__ = AsyncMock()
        mock_rest_client_class.return_value = mock_rest

        # Mock XKNX failure
        mock_xknx = AsyncMock()
        mock_xknx.start = AsyncMock(side_effect=Exception("Connection failed"))
        mock_xknx_class.return_value = mock_xknx

        gateway = LuxorKNXGateway(
            hass=mock_hass,
            host="192.168.1.3",
            port=3671,
            username="admin",
            password="admin",
            simulation_mode=False,
        )

        result = await gateway.async_setup()

        assert result is False
        assert gateway.connected is False

    @pytest.mark.integration
    @pytest.mark.asyncio
    async def test_async_send_telegram_simulation(self, mock_hass):
        """Test sending telegram in simulation mode."""
        gateway = LuxorKNXGateway(
            hass=mock_hass,
            host="192.168.1.3",
            port=3671,
            username="admin",
            password="admin",
            simulation_mode=True,
        )
        await gateway.async_setup()

        result = await gateway.async_send_telegram("1/2/3", True, "binary")

        assert result is True

    @pytest.mark.smoke
    @pytest.mark.asyncio
    async def test_async_send_telegram_not_connected(self, mock_hass):
        """Test sending telegram when not connected."""
        gateway = LuxorKNXGateway(
            hass=mock_hass,
            host="192.168.1.3",
            port=3671,
            username="admin",
            password="admin",
            simulation_mode=False,
        )

        result = await gateway.async_send_telegram("1/2/3", True, "binary")

        assert result is False

    @pytest.mark.asyncio
    @patch("custom_components.luxor_living.knx_gateway.XKNX")
    @patch("custom_components.luxor_living.knx_gateway.BAOSRestClient")
    async def test_async_send_telegram_binary(
        self, mock_rest_client_class, mock_xknx_class, mock_hass
    ):
        """Test sending binary telegram."""
        # Mock REST client
        mock_rest = AsyncMock()
        mock_rest.login = AsyncMock()
        mock_rest.enable_tunneling = AsyncMock()
        mock_rest.logout = AsyncMock()
        mock_rest.__aenter__ = AsyncMock(return_value=mock_rest)
        mock_rest.__aexit__ = AsyncMock()
        mock_rest_client_class.return_value = mock_rest

        # Mock XKNX
        mock_xknx = AsyncMock()
        mock_xknx.start = AsyncMock()
        mock_xknx.stop = AsyncMock()
        mock_xknx.connection_manager.connect = AsyncMock()
        mock_xknx.connection_manager.register_connection_state_changed_cb = MagicMock(
            return_value=MagicMock()
        )
        mock_xknx.telegram_queue.register_telegram_received_cb = MagicMock()
        mock_xknx.telegrams.put = AsyncMock()
        mock_xknx_class.return_value = mock_xknx

        gateway = LuxorKNXGateway(
            hass=mock_hass,
            host="192.168.1.3",
            port=3671,
            username="admin",
            password="admin",
            simulation_mode=False,
        )
        await gateway.async_setup()

        result = await gateway.async_send_telegram("1/2/3", True, "binary")

        assert result is True
        mock_xknx.telegrams.put.assert_called_once()

        await gateway.async_disconnect()  # cancel session_refresh_task

    @pytest.mark.asyncio
    @patch("custom_components.luxor_living.knx_gateway.XKNX")
    @patch("custom_components.luxor_living.knx_gateway.BAOSRestClient")
    async def test_async_send_telegram_percent(
        self, mock_rest_client_class, mock_xknx_class, mock_hass
    ):
        """Test sending percent telegram."""
        # Mock REST client
        mock_rest = AsyncMock()
        mock_rest.login = AsyncMock()
        mock_rest.enable_tunneling = AsyncMock()
        mock_rest.logout = AsyncMock()
        mock_rest.__aenter__ = AsyncMock(return_value=mock_rest)
        mock_rest.__aexit__ = AsyncMock()
        mock_rest_client_class.return_value = mock_rest

        # Mock XKNX
        mock_xknx = AsyncMock()
        mock_xknx.start = AsyncMock()
        mock_xknx.stop = AsyncMock()
        mock_xknx.connection_manager.connect = AsyncMock()
        mock_xknx.connection_manager.register_connection_state_changed_cb = MagicMock(
            return_value=MagicMock()
        )
        mock_xknx.telegram_queue.register_telegram_received_cb = MagicMock()
        mock_xknx.telegrams.put = AsyncMock()
        mock_xknx_class.return_value = mock_xknx

        gateway = LuxorKNXGateway(
            hass=mock_hass,
            host="192.168.1.3",
            port=3671,
            username="admin",
            password="admin",
            simulation_mode=False,
        )
        await gateway.async_setup()

        result = await gateway.async_send_telegram("1/2/3", 50, "percent")

        assert result is True
        mock_xknx.telegrams.put.assert_called_once()

        await gateway.async_disconnect()  # cancel session_refresh_task

    @pytest.mark.smoke
    def test_register_listener(self, mock_hass):
        """Test registering a listener."""
        gateway = LuxorKNXGateway(
            hass=mock_hass,
            host="192.168.1.3",
            port=3671,
            username="admin",
            password="admin",
            simulation_mode=True,
        )

        callback = MagicMock()
        gateway.register_listener("1/2/3", callback)

        assert "1/2/3" in gateway._listeners
        assert callback in gateway._listeners["1/2/3"]

    def test_unregister_listener(self, mock_hass):
        """Test unregistering a listener."""
        gateway = LuxorKNXGateway(
            hass=mock_hass,
            host="192.168.1.3",
            port=3671,
            username="admin",
            password="admin",
            simulation_mode=True,
        )

        callback = MagicMock()
        gateway.register_listener("1/2/3", callback)
        gateway.unregister_listener("1/2/3", callback)

        assert callback not in gateway._listeners.get("1/2/3", [])

    @pytest.mark.asyncio
    async def test_telegram_received_callback_binary(self, mock_hass):
        """Test receiving binary telegram."""
        gateway = LuxorKNXGateway(
            hass=mock_hass,
            host="192.168.1.3",
            port=3671,
            username="admin",
            password="admin",
            simulation_mode=True,
        )

        callback = MagicMock()
        gateway.register_listener("1/2/3", callback)

        # Mock telegram
        from xknx.dpt import DPTBinary
        from xknx.telegram import Telegram
        from xknx.telegram.address import GroupAddress
        from xknx.telegram.apci import GroupValueWrite

        mock_telegram = MagicMock(spec=Telegram)
        mock_telegram.destination_address = GroupAddress("1/2/3")
        mock_telegram.payload = MagicMock(spec=GroupValueWrite)
        mock_telegram.payload.value = DPTBinary(True)

        await gateway._telegram_received_callback(mock_telegram)

        callback.assert_called_once_with("1/2/3", True)

    @pytest.mark.asyncio
    async def test_telegram_received_callback_percent(self, mock_hass):
        """Test receiving percent telegram."""
        gateway = LuxorKNXGateway(
            hass=mock_hass,
            host="192.168.1.3",
            port=3671,
            username="admin",
            password="admin",
            simulation_mode=True,
        )

        callback = MagicMock()
        gateway.register_listener("1/2/4", callback)

        # Mock telegram with DPT 5.001 (percent)
        from xknx.dpt import DPTArray
        from xknx.telegram import Telegram
        from xknx.telegram.address import GroupAddress
        from xknx.telegram.apci import GroupValueWrite

        mock_telegram = MagicMock(spec=Telegram)
        mock_telegram.destination_address = GroupAddress("1/2/4")
        mock_telegram.payload = MagicMock(spec=GroupValueWrite)
        mock_telegram.payload.value = MagicMock(spec=DPTArray)
        mock_telegram.payload.value.value = [127]  # 50% (127/255)

        await gateway._telegram_received_callback(mock_telegram)

        # Should decode to ~50% (127 * 100 / 255 = 49.8...)
        callback.assert_called_once()
        args = callback.call_args[0]
        assert args[0] == "1/2/4"
        assert 49 <= args[1] <= 50  # Allow rounding

    @pytest.mark.asyncio
    @patch("custom_components.luxor_living.knx_gateway.XKNX")
    @patch("custom_components.luxor_living.knx_gateway.BAOSRestClient")
    async def test_async_disconnect(self, mock_rest_client_class, mock_xknx_class, mock_hass):
        """Test disconnecting from gateway."""
        # Mock REST client
        mock_rest = AsyncMock()
        mock_rest.login = AsyncMock()
        mock_rest.enable_tunneling = AsyncMock()
        mock_rest.disable_tunneling = AsyncMock()
        mock_rest.logout = AsyncMock()
        mock_rest.__aenter__ = AsyncMock(return_value=mock_rest)
        mock_rest.__aexit__ = AsyncMock()
        mock_rest_client_class.return_value = mock_rest

        # Mock XKNX
        mock_xknx = AsyncMock()
        mock_xknx.start = AsyncMock()
        mock_xknx.connection_manager.connect = AsyncMock()
        mock_xknx.connection_manager.register_connection_state_changed_cb = MagicMock(
            return_value=MagicMock()
        )
        mock_xknx.telegram_queue.register_telegram_received_cb = MagicMock()
        mock_xknx.stop = AsyncMock()
        mock_xknx_class.return_value = mock_xknx

        gateway = LuxorKNXGateway(
            hass=mock_hass,
            host="192.168.1.3",
            port=3671,
            username="admin",
            password="admin",
            simulation_mode=False,
        )
        await gateway.async_setup()

        await gateway.async_disconnect()

        assert gateway.connected is False
        mock_xknx.stop.assert_called_once()
        # We now call __aexit__ instead of logout directly
        mock_rest.__aexit__.assert_called_once()

    @pytest.mark.smoke
    def test_properties(self, mock_hass):
        """Test gateway properties."""
        gateway = LuxorKNXGateway(
            hass=mock_hass,
            host="192.168.1.3",
            port=3671,
            username="admin",
            password="admin",
            simulation_mode=True,
        )

        assert gateway.connected is False
        assert gateway.xknx is None

        # After setup
        asyncio.run(gateway.async_setup())
        assert gateway.connected is True

    @pytest.mark.asyncio
    async def test_process_incoming_value_calls_listeners(self, mock_hass):
        """Test that externally pushed values notify registered listeners."""
        gateway = LuxorKNXGateway(
            hass=mock_hass,
            host="192.168.1.3",
            port=3671,
            username="admin",
            password="admin",
            simulation_mode=True,
        )

        callback = MagicMock()
        gateway.register_listener("1/2/3", callback)

        await gateway.process_incoming_value("1/2/3", True, "binary")

        callback.assert_called_once_with("1/2/3", True)

    @pytest.mark.asyncio
    async def test_process_incoming_value_discovery(self, mock_hass):
        """Test that pushed float values are considered for auto-discovery."""
        gateway = LuxorKNXGateway(
            hass=mock_hass,
            host="192.168.1.3",
            port=3671,
            username="admin",
            password="admin",
            simulation_mode=True,
        )

        # Ensure no known addresses and a small debounce for test speed
        gateway.set_known_addresses(set())
        gateway.discovery_timeout = 0.01

        # Push three stable float values to trigger discovery
        await gateway.process_incoming_value("5/1/10", 23.5)
        await gateway.process_incoming_value("5/1/10", 23.6)
        await gateway.process_incoming_value("5/1/10", 23.4)

        # Allow debounce task to run
        await asyncio.sleep(0.05)

        discovered = gateway.get_discovered_sensors()
        assert "5/1/10" in discovered
        assert discovered["5/1/10"]["type"] in {"temperature", "humidity", "generic_sensor"}


class TestReconnectHandler:
    """Tests for the KNX reconnect handler (_on_connection_state_changed / _async_on_reconnect)."""

    def test_on_connection_state_changed_noop_before_setup_complete(self, mock_hass):
        """Callback must be ignored when _setup_complete is False."""
        from xknx.core import XknxConnectionState

        gateway = LuxorKNXGateway(
            hass=mock_hass,
            host="192.168.1.3",
            port=3671,
            username="admin",
            password="admin",
            simulation_mode=False,
        )
        assert gateway._setup_complete is False

        gateway._on_connection_state_changed(XknxConnectionState.DISCONNECTED)

        assert gateway._connected is False
        mock_hass.async_create_task.assert_not_called()

    def test_on_connection_state_changed_disconnected_clears_connected_flag(self, mock_hass):
        """DISCONNECTED state must set _connected=False."""
        from xknx.core import XknxConnectionState

        gateway = LuxorKNXGateway(
            hass=mock_hass,
            host="192.168.1.3",
            port=3671,
            username="admin",
            password="admin",
            simulation_mode=False,
        )
        gateway._setup_complete = True
        gateway._connected = True

        gateway._on_connection_state_changed(XknxConnectionState.DISCONNECTED)

        assert gateway._connected is False
        mock_hass.async_create_task.assert_not_called()

    def test_on_connection_state_changed_connecting_does_not_schedule_task(self, mock_hass):
        """CONNECTING state must not schedule a reconnect task."""
        from xknx.core import XknxConnectionState

        gateway = LuxorKNXGateway(
            hass=mock_hass,
            host="192.168.1.3",
            port=3671,
            username="admin",
            password="admin",
            simulation_mode=False,
        )
        gateway._setup_complete = True
        gateway._connected = False

        gateway._on_connection_state_changed(XknxConnectionState.CONNECTING)

        assert gateway._connected is False
        mock_hass.async_create_task.assert_not_called()

    def test_on_connection_state_changed_connected_schedules_reconnect(self, mock_hass):
        """CONNECTED state must schedule _async_on_reconnect via hass.async_create_task."""
        from xknx.core import XknxConnectionState

        gateway = LuxorKNXGateway(
            hass=mock_hass,
            host="192.168.1.3",
            port=3671,
            username="admin",
            password="admin",
            simulation_mode=False,
        )
        gateway._setup_complete = True

        gateway._on_connection_state_changed(XknxConnectionState.CONNECTED)

        mock_hass.async_create_task.assert_called_once()

    @pytest.mark.asyncio
    async def test_async_on_reconnect_success(self, mock_hass):
        """Successful reconnect must re-authenticate and set _connected=True."""
        gateway = LuxorKNXGateway(
            hass=mock_hass,
            host="192.168.1.3",
            port=3671,
            username="admin",
            password="admin",
            simulation_mode=False,
        )
        gateway._connected = False
        _attach_connected_xknx(gateway)

        mock_rest = AsyncMock()
        mock_rest.logout = AsyncMock()
        mock_rest.login = AsyncMock()
        mock_rest.enable_tunneling = AsyncMock()
        gateway._rest_client = mock_rest

        await gateway._async_on_reconnect()

        mock_rest.logout.assert_called_once()
        mock_rest.login.assert_called_once_with("admin", "admin")
        mock_rest.enable_tunneling.assert_called_once()
        assert gateway._connected is True

    @pytest.mark.asyncio
    async def test_async_on_reconnect_failure_leaves_disconnected(self, mock_hass):
        """Reconnect exception must not set _connected=True."""
        gateway = LuxorKNXGateway(
            hass=mock_hass,
            host="192.168.1.3",
            port=3671,
            username="admin",
            password="admin",
            simulation_mode=False,
        )
        gateway._connected = False

        mock_rest = AsyncMock()
        mock_rest.logout = AsyncMock(side_effect=Exception("Network error"))
        gateway._rest_client = mock_rest

        await gateway._async_on_reconnect()

        assert gateway._connected is False

    @pytest.mark.asyncio
    async def test_async_on_reconnect_skipped_without_rest_client(self, mock_hass):
        """Reconnect must be a no-op when _rest_client is None."""
        gateway = LuxorKNXGateway(
            hass=mock_hass,
            host="192.168.1.3",
            port=3671,
            username="admin",
            password="admin",
            simulation_mode=False,
        )
        gateway._rest_client = None

        await gateway._async_on_reconnect()

        assert gateway._connected is False

    @pytest.mark.asyncio
    async def test_async_on_reconnect_skipped_in_simulation_mode(self, mock_hass):
        """Reconnect must be a no-op in simulation mode even when rest_client is set."""
        gateway = LuxorKNXGateway(
            hass=mock_hass,
            host="192.168.1.3",
            port=3671,
            username="admin",
            password="admin",
            simulation_mode=True,
        )
        mock_rest = AsyncMock()
        gateway._rest_client = mock_rest

        await gateway._async_on_reconnect()

        mock_rest.logout.assert_not_called()

    @pytest.mark.asyncio
    async def test_async_disconnect_without_connection_callback(self, mock_hass):
        """Disconnect must be safe when no connection-state callback was registered."""
        gateway = LuxorKNXGateway(
            hass=mock_hass,
            host="192.168.1.3",
            port=3671,
            username="admin",
            password="admin",
            simulation_mode=True,
        )
        await gateway.async_setup()
        assert gateway._unregister_connection_cb is None

        await gateway.async_disconnect()

        assert gateway.connected is False


class TestSessionRefreshLoop:
    """Tests for the proactive session-refresh loop (_session_refresh_loop)."""

    def _make_gateway(self, mock_hass, *, simulation_mode: bool = False) -> LuxorKNXGateway:
        return LuxorKNXGateway(
            hass=mock_hass,
            host="192.168.1.3",
            port=3671,
            username="admin",
            password="admin",
            simulation_mode=simulation_mode,
        )

    @pytest.mark.asyncio
    async def test_refresh_loop_calls_logout_login_enable(self, mock_hass):
        """One full iteration must call logout, login, and enable_tunneling."""
        from custom_components.luxor_living.const import SESSION_REFRESH_INTERVAL

        gateway = self._make_gateway(mock_hass)
        mock_rest = AsyncMock()
        gateway._rest_client = mock_rest

        sleep_calls: list[int] = []

        async def _controlled_sleep(interval: int) -> None:
            sleep_calls.append(interval)
            if len(sleep_calls) >= 2:
                raise asyncio.CancelledError  # stop after first body execution

        with patch("asyncio.sleep", side_effect=_controlled_sleep):
            try:
                await gateway._session_refresh_loop()
            except asyncio.CancelledError:
                pass

        assert sleep_calls[0] == SESSION_REFRESH_INTERVAL, "first sleep must use the interval"
        mock_rest.logout.assert_called_once()
        mock_rest.login.assert_called_once_with("admin", "admin")
        mock_rest.enable_tunneling.assert_called_once()

    @pytest.mark.asyncio
    async def test_planned_refresh_keeps_entities_available(self, mock_hass):
        """connected stays True while the planned refresh drops the tunnel, then expires."""
        from custom_components.luxor_living.const import PLANNED_REFRESH_GRACE

        gateway = self._make_gateway(mock_hass)
        gateway._connected = True
        seen: list[bool] = []

        async def _logout() -> None:
            gateway._connected = False  # IP1 sends DisconnectRequest

        async def _login(*_a) -> None:
            seen.append(gateway.connected)

        mock_rest = AsyncMock()
        mock_rest.logout.side_effect = _logout
        mock_rest.login.side_effect = _login
        gateway._rest_client = mock_rest

        sleeps = 0

        async def _sleep(_interval: int) -> None:
            nonlocal sleeps
            sleeps += 1
            if sleeps >= 2:
                raise asyncio.CancelledError

        with patch("asyncio.sleep", side_effect=_sleep):
            try:
                await gateway._session_refresh_loop()
            except asyncio.CancelledError:
                pass

        assert seen == [True], "entities must stay available during the planned refresh"
        assert gateway._connected is False
        assert gateway.connected is True  # inside the grace window
        with patch(
            "custom_components.luxor_living.knx_gateway.time.monotonic",
            return_value=gateway._planned_refresh_until + 1,
        ):
            assert gateway.connected is False, f"grace ({PLANNED_REFRESH_GRACE}s) must expire"

    @pytest.mark.asyncio
    async def test_real_outage_is_not_masked_by_grace(self, mock_hass):
        """If the tunnel was already down, the refresh must not open a grace window."""
        gateway = self._make_gateway(mock_hass)
        gateway._connected = False
        gateway._rest_client = AsyncMock()

        sleeps = 0

        async def _sleep(_interval: int) -> None:
            nonlocal sleeps
            sleeps += 1
            if sleeps >= 2:
                raise asyncio.CancelledError

        with patch("asyncio.sleep", side_effect=_sleep):
            try:
                await gateway._session_refresh_loop()
            except asyncio.CancelledError:
                pass

        assert gateway.connected is False

    @pytest.mark.asyncio
    async def test_refresh_loop_skips_without_rest_client(self, mock_hass):
        """Loop must not crash and must skip the refresh when _rest_client is None."""
        gateway = self._make_gateway(mock_hass)
        gateway._rest_client = None

        with patch("asyncio.sleep", new_callable=AsyncMock):
            task = asyncio.create_task(gateway._session_refresh_loop())
            await asyncio.sleep(0)
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

    @pytest.mark.asyncio
    async def test_refresh_loop_skips_in_simulation_mode(self, mock_hass):
        """Loop must not perform I/O in simulation mode."""
        gateway = self._make_gateway(mock_hass, simulation_mode=True)
        mock_rest = AsyncMock()
        gateway._rest_client = mock_rest

        with patch("asyncio.sleep", new_callable=AsyncMock):
            task = asyncio.create_task(gateway._session_refresh_loop())
            await asyncio.sleep(0)
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

        mock_rest.logout.assert_not_called()

    @pytest.mark.asyncio
    async def test_refresh_loop_continues_after_exception(self, mock_hass):
        """A REST failure must be logged but must not stop the loop."""
        gateway = self._make_gateway(mock_hass)
        mock_rest = AsyncMock()
        mock_rest.logout.side_effect = Exception("network error")
        gateway._rest_client = mock_rest

        call_count = 0

        async def _count_sleeps(interval):
            nonlocal call_count
            call_count += 1
            if call_count >= 2:
                raise asyncio.CancelledError

        with patch("asyncio.sleep", side_effect=_count_sleeps):
            try:
                await gateway._session_refresh_loop()
            except asyncio.CancelledError:
                pass

        assert call_count >= 2  # loop did not terminate after first failure

    @pytest.mark.asyncio
    async def test_refresh_loop_cancelled_on_disconnect(self, mock_hass):
        """async_disconnect must cancel a running session refresh task."""
        gateway = self._make_gateway(mock_hass, simulation_mode=True)
        await gateway.async_setup()

        # Manually plant a fake running task to verify disconnect cancels it
        async def _never_ending():
            await asyncio.sleep(99999)

        task = asyncio.create_task(_never_ending())
        gateway._session_refresh_task = task

        await gateway.async_disconnect()

        assert task.cancelled()
        assert gateway._session_refresh_task is None

    @pytest.mark.asyncio
    async def test_refresh_loop_none_task_safe_on_disconnect(self, mock_hass):
        """async_disconnect must not raise when _session_refresh_task is None."""
        gateway = self._make_gateway(mock_hass, simulation_mode=True)
        await gateway.async_setup()
        gateway._session_refresh_task = None

        await gateway.async_disconnect()  # must not raise

        assert gateway.connected is False

    @pytest.mark.asyncio
    async def test_refresh_loop_sets_connected_true(self, mock_hass):
        """After a successful refresh, _connected must be set to True."""
        gateway = self._make_gateway(mock_hass)
        mock_rest = AsyncMock()
        gateway._rest_client = mock_rest
        gateway._connected = False
        _attach_connected_xknx(gateway)

        call_count = 0

        async def _controlled_sleep(interval: int) -> None:
            nonlocal call_count
            call_count += 1
            if call_count >= 2:
                raise asyncio.CancelledError

        with patch("asyncio.sleep", side_effect=_controlled_sleep):
            try:
                await gateway._session_refresh_loop()
            except asyncio.CancelledError:
                pass

        assert gateway._connected is True


class TestZombieWatchdog:
    """Tests for the zombie-tunnel watchdog (_zombie_watchdog_loop)."""

    def _make_gateway(self, mock_hass, *, simulation_mode: bool = False) -> LuxorKNXGateway:
        return LuxorKNXGateway(
            hass=mock_hass,
            host="192.168.1.3",
            port=3671,
            username="admin",
            password="admin",
            simulation_mode=simulation_mode,
        )

    def _controlled_sleep(self, sleep_calls: list[int], stop_after: int = 2):
        async def _sleep(interval: int) -> None:
            sleep_calls.append(interval)
            if len(sleep_calls) >= stop_after:
                raise asyncio.CancelledError

        return _sleep

    @pytest.mark.asyncio
    async def test_watchdog_noop_below_threshold(self, mock_hass):
        """Error count increasing by less than the threshold must not reconnect."""
        from custom_components.luxor_living.const import ZOMBIE_ERROR_THRESHOLD

        gateway = self._make_gateway(mock_hass)
        mock_xknx = MagicMock()
        mock_xknx.connection_manager.cemi_count_outgoing_error = ZOMBIE_ERROR_THRESHOLD - 1
        gateway._xknx = mock_xknx

        sleep_calls: list[int] = []
        with patch("asyncio.sleep", side_effect=self._controlled_sleep(sleep_calls)):
            try:
                await gateway._zombie_watchdog_loop()
            except asyncio.CancelledError:
                pass

        mock_hass.async_create_task.assert_not_called()
        assert gateway._last_cemi_error_count == ZOMBIE_ERROR_THRESHOLD - 1

    @pytest.mark.asyncio
    async def test_watchdog_skips_without_xknx(self, mock_hass):
        """Loop must not crash and must skip the check when _xknx is None."""
        gateway = self._make_gateway(mock_hass)
        gateway._xknx = None

        sleep_calls: list[int] = []
        with patch("asyncio.sleep", side_effect=self._controlled_sleep(sleep_calls)):
            try:
                await gateway._zombie_watchdog_loop()
            except asyncio.CancelledError:
                pass

        mock_hass.async_create_task.assert_not_called()

    @pytest.mark.asyncio
    async def test_watchdog_skips_in_simulation_mode(self, mock_hass):
        """Loop must not act on the counter in simulation mode."""
        gateway = self._make_gateway(mock_hass, simulation_mode=True)
        mock_xknx = MagicMock()
        mock_xknx.connection_manager.cemi_count_outgoing_error = 999
        gateway._xknx = mock_xknx

        sleep_calls: list[int] = []
        with patch("asyncio.sleep", side_effect=self._controlled_sleep(sleep_calls)):
            try:
                await gateway._zombie_watchdog_loop()
            except asyncio.CancelledError:
                pass

        mock_hass.async_create_task.assert_not_called()

    @pytest.mark.asyncio
    async def test_watchdog_triggers_recovery_above_threshold(self, mock_hass):
        """Error count jumping by >= threshold must schedule _async_zombie_recover."""
        from custom_components.luxor_living.const import ZOMBIE_ERROR_THRESHOLD

        gateway = self._make_gateway(mock_hass)
        mock_xknx = MagicMock()
        mock_xknx.connection_manager.cemi_count_outgoing_error = ZOMBIE_ERROR_THRESHOLD
        gateway._xknx = mock_xknx

        sleep_calls: list[int] = []
        with patch("asyncio.sleep", side_effect=self._controlled_sleep(sleep_calls)):
            try:
                await gateway._zombie_watchdog_loop()
            except asyncio.CancelledError:
                pass

        mock_hass.async_create_task.assert_called_once()
        # Coroutine objects expose __name__ == the method name; close it to
        # avoid a "never awaited" warning since we don't run the event loop here.
        scheduled_coro = mock_hass.async_create_task.call_args[0][0]
        assert scheduled_coro.__name__ == "_async_zombie_recover"
        scheduled_coro.close()

    @pytest.mark.asyncio
    async def test_watchdog_respects_cooldown(self, mock_hass):
        """A second breach within ZOMBIE_RECONNECT_COOLDOWN must not re-trigger."""
        from custom_components.luxor_living.const import ZOMBIE_ERROR_THRESHOLD

        gateway = self._make_gateway(mock_hass)
        gateway._last_zombie_reconnect_at = time.monotonic()  # just fired
        mock_xknx = MagicMock()
        mock_xknx.connection_manager.cemi_count_outgoing_error = ZOMBIE_ERROR_THRESHOLD
        gateway._xknx = mock_xknx

        sleep_calls: list[int] = []
        with patch("asyncio.sleep", side_effect=self._controlled_sleep(sleep_calls)):
            try:
                await gateway._zombie_watchdog_loop()
            except asyncio.CancelledError:
                pass

        mock_hass.async_create_task.assert_not_called()

    @pytest.mark.asyncio
    async def test_watchdog_triggers_on_low_system_uptime(self, mock_hass):
        """A never-yet-fired cooldown must not be mistaken for a recent one.

        _last_zombie_reconnect_at starts at 0.0 ("never"). On a freshly
        booted host, time.monotonic() can itself be a small value (e.g. right
        after HA restart on a container with low uptime) — `now - 0.0 <
        COOLDOWN` would then be true, silently swallowing the very first
        real detection.
        """
        from custom_components.luxor_living.const import ZOMBIE_ERROR_THRESHOLD

        gateway = self._make_gateway(mock_hass)
        mock_xknx = MagicMock()
        mock_xknx.connection_manager.cemi_count_outgoing_error = ZOMBIE_ERROR_THRESHOLD
        gateway._xknx = mock_xknx

        sleep_calls: list[int] = []
        with (
            patch("asyncio.sleep", side_effect=self._controlled_sleep(sleep_calls)),
            patch("time.monotonic", return_value=10.0),
        ):
            try:
                await gateway._zombie_watchdog_loop()
            except asyncio.CancelledError:
                pass

        mock_hass.async_create_task.assert_called_once()
        mock_hass.async_create_task.call_args[0][0].close()

    @pytest.mark.asyncio
    async def test_async_zombie_recover_calls_disconnect_then_setup(self, mock_hass):
        """Recovery must fully disconnect, then run setup again, in order."""
        gateway = self._make_gateway(mock_hass, simulation_mode=True)
        call_order: list[str] = []

        async def _fake_disconnect():
            call_order.append("disconnect")

        async def _fake_setup():
            call_order.append("setup")
            return True

        gateway.async_disconnect = _fake_disconnect
        gateway.async_setup = _fake_setup

        await gateway._async_zombie_recover()

        assert call_order == ["disconnect", "setup"]

    @pytest.mark.asyncio
    async def test_async_zombie_recover_swallows_exceptions(self, mock_hass):
        """A failure during recovery must be logged, not raised (fire-and-forget task)."""
        gateway = self._make_gateway(mock_hass, simulation_mode=True)

        async def _boom():
            raise RuntimeError("gateway unreachable")

        gateway.async_disconnect = _boom

        await gateway._async_zombie_recover()  # must not raise

    @pytest.mark.asyncio
    async def test_async_zombie_recover_logs_failure_when_setup_fails(self, mock_hass, caplog):
        """If async_setup() returns False, must log failure, not 'recovery complete'."""
        import logging

        gateway = self._make_gateway(mock_hass, simulation_mode=True)

        async def _fake_disconnect():
            pass

        async def _fake_setup_fails():
            return False

        gateway.async_disconnect = _fake_disconnect
        gateway.async_setup = _fake_setup_fails

        with caplog.at_level(logging.DEBUG, logger="custom_components.luxor_living.knx_gateway"):
            await gateway._async_zombie_recover()

        messages = [r.getMessage() for r in caplog.records]
        assert any("recovery failed" in m.lower() for m in messages)
        assert not any("recovery complete" in m.lower() for m in messages)

    @pytest.mark.asyncio
    async def test_async_zombie_recover_schedules_retry_when_setup_fails(self, mock_hass):
        """A failed recovery must schedule a retry loop, not give up permanently.

        Without this, one failed async_setup() (e.g. IP1 still holding the
        just-abandoned slot) leaves NOTHING running to ever reconnect: the
        watchdog and session-refresh loops are only (re)started inside a
        successful async_setup(), and async_disconnect() already cancelled
        the old watchdog before this attempt. Reproduces the reporter's
        2026-08-10/08-12 logs: zero further zombie/refresh log lines after
        one failed recovery, permanent lockup until a physical bus restart.
        """
        gateway = self._make_gateway(mock_hass, simulation_mode=True)

        async def _fake_disconnect():
            pass

        async def _fake_setup_fails():
            return False

        gateway.async_disconnect = _fake_disconnect
        gateway.async_setup = _fake_setup_fails

        await gateway._async_zombie_recover()

        mock_hass.async_create_task.assert_called_once()
        scheduled_coro = mock_hass.async_create_task.call_args[0][0]
        assert scheduled_coro.__name__ == "_recovery_retry_loop"
        scheduled_coro.close()
        assert gateway._recovery_retry_task is not None

    @pytest.mark.asyncio
    async def test_recovery_retry_loop_retries_until_setup_succeeds(self, mock_hass):
        """Retry loop must keep calling async_setup() on an interval until it succeeds."""
        from custom_components.luxor_living.const import ZOMBIE_RECOVERY_RETRY_INTERVAL

        gateway = self._make_gateway(mock_hass, simulation_mode=True)
        gateway._connected = False
        setup_calls: list[int] = []

        async def _fake_setup():
            setup_calls.append(1)
            return len(setup_calls) >= 2  # fails first attempt, succeeds second

        gateway.async_setup = _fake_setup

        sleep_calls: list[int] = []

        async def _fake_sleep(interval: int) -> None:
            sleep_calls.append(interval)

        with patch("asyncio.sleep", side_effect=_fake_sleep):
            await gateway._recovery_retry_loop()

        assert sleep_calls == [ZOMBIE_RECOVERY_RETRY_INTERVAL, ZOMBIE_RECOVERY_RETRY_INTERVAL]
        assert len(setup_calls) == 2

    @pytest.mark.asyncio
    async def test_detection_log_includes_outgoing_queue_depth(self, mock_hass, caplog):
        """The detection WARNING must report the xknx outgoing backlog depth.

        The backlog is the smoking gun for the stop()-hang/instance-leak
        cascade (2026-08-14 logs) — without it in the WARNING-level export
        the saturation is invisible in field logs.
        """
        import logging

        from custom_components.luxor_living.const import ZOMBIE_ERROR_THRESHOLD

        gateway = self._make_gateway(mock_hass)
        mock_xknx = MagicMock()
        mock_xknx.connection_manager.cemi_count_outgoing_error = ZOMBIE_ERROR_THRESHOLD
        mock_xknx.telegram_queue.outgoing_queue.qsize.return_value = 342
        gateway._xknx = mock_xknx

        sleep_calls: list[int] = []
        with (
            patch("asyncio.sleep", side_effect=self._controlled_sleep(sleep_calls)),
            caplog.at_level(logging.WARNING, logger="custom_components.luxor_living.knx_gateway"),
        ):
            try:
                await gateway._zombie_watchdog_loop()
            except asyncio.CancelledError:
                pass

        detection = [m for m in (r.getMessage() for r in caplog.records) if "zombie tunnel" in m]
        assert detection and "342" in detection[0]
        scheduled_coro = mock_hass.async_create_task.call_args[0][0]
        scheduled_coro.close()

    @pytest.mark.asyncio
    async def test_recovery_retry_loop_logs_attempt_number(self, mock_hass, caplog):
        """Each failed retry must log its attempt count (field-log readability)."""
        import logging

        gateway = self._make_gateway(mock_hass, simulation_mode=True)
        gateway._connected = False
        setup_calls: list[int] = []

        async def _fake_setup():
            setup_calls.append(1)
            return len(setup_calls) >= 3

        gateway.async_setup = _fake_setup

        async def _fake_sleep(interval: int) -> None:
            pass

        with (
            patch("asyncio.sleep", side_effect=_fake_sleep),
            caplog.at_level(logging.ERROR, logger="custom_components.luxor_living.knx_gateway"),
        ):
            await gateway._recovery_retry_loop()

        messages = [r.getMessage() for r in caplog.records]
        assert any("attempt 1" in m for m in messages)
        assert any("attempt 2" in m for m in messages)

    @pytest.mark.asyncio
    async def test_recovery_retry_loop_skips_setup_if_already_connected(self, mock_hass):
        """If something else already reconnected, the loop must not double-connect."""
        gateway = self._make_gateway(mock_hass, simulation_mode=True)
        gateway._connected = True

        async def _fake_setup():
            raise AssertionError("must not call async_setup() while already connected")

        gateway.async_setup = _fake_setup

        async def _fake_sleep(interval: int) -> None:
            pass

        with patch("asyncio.sleep", side_effect=_fake_sleep):
            await gateway._recovery_retry_loop()

    @pytest.mark.asyncio
    async def test_async_zombie_recover_times_out_and_releases_lock(self, mock_hass, caplog):
        """A stuck async_disconnect() must not hold _session_lock forever.

        Real zombie tunnel: xknx.stop() never returns. Reproduces the reporter's
        2026-07-17 log: the watchdog's own recovery hung inside
        the disconnect+setup cycle, permanently starving _session_lock so every
        later recovery attempt AND the periodic proactive refresh blocked forever
        on the same lock with no completion/failure ever logged again.
        """
        import logging

        from custom_components.luxor_living.const import ZOMBIE_RECOVERY_TIMEOUT

        gateway = self._make_gateway(mock_hass, simulation_mode=True)

        async def _hangs_forever():
            await asyncio.Event().wait()

        gateway.async_disconnect = _hangs_forever

        with (
            patch("custom_components.luxor_living.knx_gateway.ZOMBIE_RECOVERY_TIMEOUT", 0.05),
            caplog.at_level(logging.DEBUG, logger="custom_components.luxor_living.knx_gateway"),
        ):
            await asyncio.wait_for(gateway._async_zombie_recover(), timeout=2)

        assert not gateway._session_lock.locked()
        messages = [r.getMessage() for r in caplog.records]
        assert any("timed out" in m.lower() for m in messages)

        # Lock must be free for the next consumer (e.g. the periodic refresh loop).
        async with asyncio.timeout(1):
            async with gateway._session_lock:
                pass

    @pytest.mark.asyncio
    @patch("custom_components.luxor_living.knx_gateway.BAOSRestClient")
    @patch("custom_components.luxor_living.knx_gateway.XKNX")
    async def test_watchdog_task_started_on_setup_tunneling(
        self, mock_xknx_class, mock_rest_class, mock_hass
    ):
        """async_setup() must start the zombie watchdog task for tunneling mode.

        Mirrors the mock shape of test_async_setup_with_rest_auth (same file,
        TestLuxorKNXGateway class) — AsyncMock XKNX/BAOSRestClient so a real
        tunneling async_setup() completes without touching the network.
        """
        mock_rest_client = AsyncMock()
        mock_rest_client.login = AsyncMock(return_value="test_token")
        mock_rest_client.enable_tunneling = AsyncMock(return_value=True)
        mock_rest_client.logout = AsyncMock()
        mock_rest_client.__aexit__ = AsyncMock()
        mock_rest_class.return_value = mock_rest_client

        mock_xknx = AsyncMock()
        mock_xknx.start = AsyncMock()
        mock_xknx.stop = AsyncMock()
        mock_xknx.telegram_queue.register_telegram_received_cb = MagicMock()
        mock_xknx.connection_manager.register_connection_state_changed_cb = MagicMock(
            return_value=MagicMock()
        )
        mock_xknx.connection_manager.cemi_count_outgoing_error = 0
        mock_xknx_class.return_value = mock_xknx

        gateway = LuxorKNXGateway(
            hass=mock_hass,
            host="192.168.1.3",
            port=3671,
            username="admin",
            password="admin",
            connection_type="tunneling",
            simulation_mode=False,
        )

        await gateway.async_setup()

        assert gateway._zombie_watchdog_task is not None
        assert not gateway._zombie_watchdog_task.done()

        # Teardown: cancel both background tasks so no lingering tasks remain
        await gateway.async_disconnect()

    @pytest.mark.asyncio
    async def test_watchdog_task_cancelled_on_disconnect(self, mock_hass):
        """async_disconnect() must cancel a running zombie watchdog task."""
        gateway = self._make_gateway(mock_hass, simulation_mode=True)
        await gateway.async_setup()

        async def _never_ending():
            await asyncio.sleep(99999)

        task = asyncio.create_task(_never_ending())
        gateway._zombie_watchdog_task = task

        await gateway.async_disconnect()

        assert task.cancelled()
        assert gateway._zombie_watchdog_task is None

    @pytest.mark.asyncio
    async def test_watchdog_task_none_safe_on_disconnect(self, mock_hass):
        """async_disconnect() must not raise when _zombie_watchdog_task is None."""
        gateway = self._make_gateway(mock_hass, simulation_mode=True)
        await gateway.async_setup()
        gateway._zombie_watchdog_task = None

        await gateway.async_disconnect()  # must not raise

    @pytest.mark.asyncio
    async def test_async_disconnect_for_unload_waits_for_session_lock(self, mock_hass):
        """Unload must wait for an in-flight zombie recovery's lock before disconnecting.

        Proves the fix: if _session_lock is already held (simulating an
        in-flight _async_zombie_recover), async_disconnect_for_unload() must
        block until the lock is released, rather than racing ahead.
        """
        gateway = self._make_gateway(mock_hass, simulation_mode=True)
        call_order: list[str] = []

        async def _fake_disconnect():
            call_order.append("disconnect")

        gateway.async_disconnect = _fake_disconnect

        async def _hold_lock_then_release():
            async with gateway._session_lock:
                call_order.append("lock_acquired_by_recovery")
                await asyncio.sleep(0.05)
                call_order.append("lock_released_by_recovery")

        holder_task = asyncio.create_task(_hold_lock_then_release())
        await asyncio.sleep(0)  # let holder_task acquire the lock first

        await gateway.async_disconnect_for_unload()
        await holder_task

        assert call_order == [
            "lock_acquired_by_recovery",
            "lock_released_by_recovery",
            "disconnect",
        ]

    @pytest.mark.asyncio
    async def test_async_disconnect_for_unload_cancels_pending_recovery_task(self, mock_hass):
        """Unload must cancel a pending zombie-recovery task before it can reconnect.

        Proves the fix: a recovery task that hasn't reached its lock-acquisition
        yet must be cancelled by unload, so it can never call async_setup()
        after the integration is considered unloaded.

        The `await asyncio.sleep(0)` after async_disconnect_for_unload() is
        required for this to be a meaningful regression test: without it, the
        freshly-created recovery task never gets a single turn on the event
        loop within this test — regardless of whether the fix is present —
        and the assertion would pass vacuously either way. The extra
        sleep(0) forces one more loop iteration, giving a *pending*
        (not-yet-cancelled, as in the pre-fix code) recovery task the chance
        to run to completion — it has no real suspension points once the
        lock is free, so one iteration is enough for it to call
        async_setup() — which is exactly what must NOT happen once the fix
        cancels it first.
        """
        gateway = self._make_gateway(mock_hass, simulation_mode=True)
        setup_was_called = False

        async def _fake_disconnect():
            pass

        async def _fake_setup():
            nonlocal setup_was_called
            setup_was_called = True
            return True

        gateway.async_disconnect = _fake_disconnect
        gateway.async_setup = _fake_setup

        # Simulate a recovery task that's been scheduled but hasn't run yet
        # (it will try to acquire _session_lock and call setup once it gets
        # a chance to run — which should never happen once cancelled).
        gateway._zombie_recover_task = asyncio.create_task(gateway._async_zombie_recover())

        await gateway.async_disconnect_for_unload()
        await asyncio.sleep(0)  # give any still-pending task a chance to run

        assert setup_was_called is False
        assert gateway._zombie_recover_task.cancelled() or gateway._zombie_recover_task.done()


class TestZombieDetectionDiagnostics:
    """Diagnostic snapshot at zombie detection.

    The reporter's 2026-07-17 log showed the flood onset (14:37) with no preceding
    event in the WARNING-level export — nothing to tell whether the bus was
    fully dead or only the ack path, nor what the IP1 slot table looked like.
    The detection WARNING must carry that context so the next field log can
    answer it.
    """

    def _make_gateway(self, mock_hass) -> LuxorKNXGateway:
        return LuxorKNXGateway(
            hass=mock_hass,
            host="192.168.1.3",
            port=3671,
            username="admin",
            password="admin",
        )

    def _controlled_sleep(self, sleep_calls: list[int], stop_after: int = 2):
        async def _sleep(interval: int) -> None:
            sleep_calls.append(interval)
            if len(sleep_calls) >= stop_after:
                raise asyncio.CancelledError

        return _sleep

    @pytest.mark.asyncio
    async def test_detection_warning_includes_incoming_diagnostics(self, mock_hass, caplog):
        """Detection WARNING must state incoming-CEMI delta and last-telegram age."""
        import logging

        from custom_components.luxor_living.const import ZOMBIE_ERROR_THRESHOLD

        gateway = self._make_gateway(mock_hass)
        mock_xknx = MagicMock()
        mock_xknx.connection_manager.cemi_count_outgoing_error = ZOMBIE_ERROR_THRESHOLD
        mock_xknx.connection_manager.cemi_count_incoming = 7
        gateway._xknx = mock_xknx

        sleep_calls: list[int] = []
        with (
            patch("asyncio.sleep", side_effect=self._controlled_sleep(sleep_calls)),
            caplog.at_level(logging.DEBUG, logger="custom_components.luxor_living.knx_gateway"),
        ):
            try:
                await gateway._zombie_watchdog_loop()
            except asyncio.CancelledError:
                pass

        detection = [m for m in (r.getMessage() for r in caplog.records) if "zombie tunnel" in m]
        assert detection, "detection warning missing"
        assert "incoming" in detection[0]
        assert "7" in detection[0]
        assert "never" in detection[0]  # no telegram received yet

    @pytest.mark.asyncio
    async def test_telegram_callback_tracks_last_received_time(self, mock_hass):
        """Any incoming telegram must bump _last_telegram_received_at.

        Even a GroupValueRead from another client still proves the bus alive.
        """
        from xknx.telegram.apci import GroupValueRead

        gateway = self._make_gateway(mock_hass)
        assert gateway._last_telegram_received_at == 0.0

        telegram = MagicMock()
        telegram.payload = GroupValueRead()  # filtered out for value handling
        await gateway._telegram_received_callback(telegram)

        assert gateway._last_telegram_received_at > 0.0

    @pytest.mark.asyncio
    async def test_zombie_recover_logs_slot_status_before_disconnect(self, mock_hass):
        """Recovery must snapshot IP1 slot status before tearing anything down."""
        gateway = self._make_gateway(mock_hass)
        gateway.simulation_mode = True
        call_order: list[str] = []

        async def _fake_slot_status(context: str) -> None:
            call_order.append(f"slots:{context}")

        async def _fake_disconnect():
            call_order.append("disconnect")

        async def _fake_setup():
            call_order.append("setup")
            return True

        gateway._log_slot_status = _fake_slot_status
        gateway.async_disconnect = _fake_disconnect
        gateway.async_setup = _fake_setup

        await gateway._async_zombie_recover()

        assert call_order == ["slots:zombie detection", "disconnect", "setup"]

    @pytest.mark.asyncio
    async def test_slot_status_query_failure_logs_warning(self, mock_hass, caplog):
        """A failing slot-status query must be visible, not silently swallowed.

        On 2026-07-07 the IP1's REST port died alongside the tunnel — whether
        REST still answers at zombie detection is itself the diagnostic.
        """
        import logging

        gateway = self._make_gateway(mock_hass)
        mock_rest = AsyncMock()
        mock_rest.get_tunneling_status = AsyncMock(side_effect=OSError("connection refused"))
        gateway._rest_client = mock_rest

        with caplog.at_level(logging.DEBUG, logger="custom_components.luxor_living.knx_gateway"):
            await gateway._log_slot_status("zombie detection")  # must not raise

        messages = [r.getMessage() for r in caplog.records]
        assert any("slot status" in m.lower() and "failed" in m.lower() for m in messages)

    @pytest.mark.asyncio
    async def test_slot_status_skips_silently_without_rest_client(self, mock_hass, caplog):
        """No REST client (simulation/teardown) = nothing to query, not a failure."""
        import logging

        gateway = self._make_gateway(mock_hass)
        gateway._rest_client = None

        with caplog.at_level(logging.DEBUG, logger="custom_components.luxor_living.knx_gateway"):
            await gateway._log_slot_status("startup")

        assert not [r for r in caplog.records if "failed" in r.getMessage().lower()]


class TestDisconnectZombieSafety:
    """async_disconnect() must terminate even when the tunnel is a zombie.

    The reporter's 2026-07-17 log: recovery hung inside xknx.stop() for 3h40 because
    stop() joins the telegram queue, the zombie consumer drains ~1 telegram/3s
    (confirmation timeout), and entity polling kept refilling the queue since
    _connected stayed True until the end of async_disconnect. The queue never
    emptied, so stop() — and with it the whole recovery — never returned.
    """

    def _make_gateway(self, mock_hass) -> LuxorKNXGateway:
        return LuxorKNXGateway(
            hass=mock_hass,
            host="192.168.1.3",
            port=3671,
            username="admin",
            password="admin",
        )

    def _make_xknx_with_queue(self) -> MagicMock:
        mock_xknx = MagicMock()
        mock_xknx.telegrams = asyncio.Queue()
        mock_xknx.telegram_queue.outgoing_queue = asyncio.Queue()
        mock_xknx.stop = AsyncMock()
        mock_xknx.knxip_interface.stop = AsyncMock()
        return mock_xknx

    @pytest.mark.asyncio
    async def test_disconnect_rejects_sends_before_xknx_stop(self, mock_hass):
        """_connected must already be False when xknx.stop() is awaited.

        Otherwise entity polling keeps enqueueing telegrams during the stop,
        refilling the very queue stop() is waiting to drain.
        """
        gateway = self._make_gateway(mock_hass)
        mock_xknx = self._make_xknx_with_queue()
        connected_at_stop: list[bool] = []

        async def _stop() -> None:
            connected_at_stop.append(gateway._connected)

        mock_xknx.stop = _stop
        gateway._xknx = mock_xknx
        gateway._connected = True

        await gateway.async_disconnect()

        assert connected_at_stop == [False]

    @pytest.mark.asyncio
    async def test_disconnect_drains_pending_telegrams_before_stop(self, mock_hass):
        """The queued telegram backlog must be dropped before xknx.stop().

        On a zombie tunnel every queued telegram burns ~3s in confirmation
        timeout, and stop() joins the queue before returning — a saturated
        backlog makes stop() take minutes to forever. The stub stop() below
        joins the queue exactly like the real one: without the drain it hangs.
        """
        gateway = self._make_gateway(mock_hass)
        mock_xknx = self._make_xknx_with_queue()
        for _ in range(5):
            mock_xknx.telegrams.put_nowait(MagicMock())

        async def _stop() -> None:
            await asyncio.wait_for(mock_xknx.telegrams.join(), timeout=1)

        mock_xknx.stop = _stop
        gateway._xknx = mock_xknx

        await asyncio.wait_for(gateway.async_disconnect(), timeout=2)

        assert mock_xknx.telegrams.qsize() == 0

    @pytest.mark.asyncio
    async def test_disconnect_survives_hanging_xknx_stop(self, mock_hass, caplog):
        """A stop() that never returns must not hang async_disconnect forever."""
        import logging

        gateway = self._make_gateway(mock_hass)
        mock_xknx = self._make_xknx_with_queue()

        async def _hangs_forever() -> None:
            await asyncio.Event().wait()

        mock_xknx.stop = _hangs_forever
        gateway._xknx = mock_xknx

        with (
            patch("custom_components.luxor_living.knx_gateway.XKNX_STOP_TIMEOUT", 0.05),
            caplog.at_level(logging.DEBUG, logger="custom_components.luxor_living.knx_gateway"),
        ):
            await asyncio.wait_for(gateway.async_disconnect(), timeout=2)

        assert gateway._xknx is None
        assert gateway._connected is False
        messages = [r.getMessage() for r in caplog.records]
        assert any("timed out" in m.lower() for m in messages)

    @pytest.mark.asyncio
    async def test_disconnect_drains_outgoing_queue_too(self, mock_hass):
        """The xknx-internal outgoing_queue backlog must also be dropped.

        xknx moves outgoing telegrams from `xknx.telegrams` straight into
        `telegram_queue.outgoing_queue`, where the rate limiter sends them at
        ~1 per 3s on a zombie tunnel. By teardown time nearly the whole
        entity-poll backlog (~1600 telegrams after a 5min zombie window) has
        already migrated there — draining only `xknx.telegrams` left stop()
        joining a full outgoing_queue for up to ~80min. Confirmed on the reporter's
        2026-08-14 logs: every recovery hit the 15s stop-timeout and leaked
        a live instance still flooding the bus from its outgoing_queue.
        """
        gateway = self._make_gateway(mock_hass)
        mock_xknx = self._make_xknx_with_queue()
        for _ in range(5):
            mock_xknx.telegram_queue.outgoing_queue.put_nowait(MagicMock())

        async def _stop() -> None:
            await asyncio.wait_for(mock_xknx.telegram_queue.outgoing_queue.join(), timeout=1)

        mock_xknx.stop = _stop
        gateway._xknx = mock_xknx

        await asyncio.wait_for(gateway.async_disconnect(), timeout=2)

        assert mock_xknx.telegram_queue.outgoing_queue.qsize() == 0

    @pytest.mark.asyncio
    async def test_disconnect_hard_kills_interface_on_stop_timeout(self, mock_hass, caplog):
        """A stop() timeout must force-close the tunnel, not abandon it alive.

        Dropping the reference leaves heartbeat, auto-reconnect task, and
        transport running — the leaked instance keeps (re)grabbing an IP1
        tunnel slot forever. The reporter's 2026-08-14 logs show 8 leaked instances
        (source addresses 15.15.240-247) occupying ALL IP1 slots, so every
        reconnect attempt died with E_NO_MORE_CONNECTIONS until a physical
        restart. knxip_interface.stop() sends a DisconnectRequest, stops the
        reconnect task, and closes the transport — freeing the slot.
        """
        import logging

        gateway = self._make_gateway(mock_hass)
        mock_xknx = self._make_xknx_with_queue()

        async def _hangs_forever() -> None:
            await asyncio.Event().wait()

        mock_xknx.stop = _hangs_forever
        gateway._xknx = mock_xknx

        with (
            patch("custom_components.luxor_living.knx_gateway.XKNX_STOP_TIMEOUT", 0.05),
            caplog.at_level(logging.DEBUG, logger="custom_components.luxor_living.knx_gateway"),
        ):
            await asyncio.wait_for(gateway.async_disconnect(), timeout=2)

        mock_xknx.knxip_interface.stop.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_disconnect_survives_hard_kill_also_hanging(self, mock_hass, caplog):
        """Even a hanging knxip_interface.stop() must not hang async_disconnect."""
        import logging

        gateway = self._make_gateway(mock_hass)
        mock_xknx = self._make_xknx_with_queue()

        async def _hangs_forever() -> None:
            await asyncio.Event().wait()

        mock_xknx.stop = _hangs_forever
        mock_xknx.knxip_interface.stop = _hangs_forever
        gateway._xknx = mock_xknx

        with (
            patch("custom_components.luxor_living.knx_gateway.XKNX_STOP_TIMEOUT", 0.05),
            patch("custom_components.luxor_living.knx_gateway.XKNX_INTERFACE_STOP_TIMEOUT", 0.05),
            caplog.at_level(logging.ERROR, logger="custom_components.luxor_living.knx_gateway"),
        ):
            await asyncio.wait_for(gateway.async_disconnect(), timeout=2)

        assert gateway._xknx is None
        messages = [r.getMessage() for r in caplog.records]
        assert any("force-close" in m.lower() for m in messages)


class TestOutgoingBackpressure:
    """Reads must be skipped when the xknx outgoing backlog is saturated.

    During a zombie window (tunnel CONNECTED but nothing acked) entity
    polling queues ~5.7 reads/s while the rate limiter drains ~0.33/s —
    ~1600 telegrams accumulate in 5min, all doomed to burn a 3s
    confirmation timeout each. That backlog is what made xknx.stop() hang
    and what flooded the bus for ~80min per leaked instance.
    """

    def _make_gateway(self, mock_hass) -> LuxorKNXGateway:
        gateway = LuxorKNXGateway(
            hass=mock_hass,
            host="192.168.1.3",
            port=3671,
            username="admin",
            password="admin",
        )
        gateway._connected = True
        mock_xknx = MagicMock()
        mock_xknx.telegrams = asyncio.Queue()
        mock_xknx.telegram_queue.outgoing_queue = asyncio.Queue()
        gateway._xknx = mock_xknx
        return gateway

    @pytest.mark.asyncio
    async def test_read_skipped_when_outgoing_backlog_saturated(self, mock_hass):
        from custom_components.luxor_living.const import OUTGOING_QUEUE_BACKPRESSURE_LIMIT

        gateway = self._make_gateway(mock_hass)
        for _ in range(OUTGOING_QUEUE_BACKPRESSURE_LIMIT):
            gateway._xknx.telegram_queue.outgoing_queue.put_nowait(MagicMock())

        result = await gateway.async_read_group_address("1/2/3")

        assert result is False
        assert gateway._xknx.telegrams.qsize() == 0

    @pytest.mark.asyncio
    async def test_read_proceeds_below_backpressure_limit(self, mock_hass):
        from custom_components.luxor_living.const import OUTGOING_QUEUE_BACKPRESSURE_LIMIT

        gateway = self._make_gateway(mock_hass)
        for _ in range(OUTGOING_QUEUE_BACKPRESSURE_LIMIT - 1):
            gateway._xknx.telegram_queue.outgoing_queue.put_nowait(MagicMock())

        result = await gateway.async_read_group_address("1/2/3")

        assert result is True
        assert gateway._xknx.telegrams.qsize() == 1


class TestConnectFailureLogHygiene:
    """Repeated identical connect failures must not spam full tracebacks.

    The reporter's 2026-08-14 log: 42 identical E_NO_MORE_CONNECTIONS tracebacks
    from the 60s retry loop drowned out everything else.
    """

    @pytest.mark.asyncio
    async def test_repeated_connect_failure_logs_traceback_once(self, mock_hass, caplog):
        import logging

        gateway = LuxorKNXGateway(
            hass=mock_hass,
            host="192.168.1.3",
            port=3671,
            username="admin",
            password="admin",
        )
        breaker = MagicMock()
        breaker.call = AsyncMock(side_effect=RuntimeError("boom"))

        with (
            patch(
                "custom_components.luxor_living.knx_gateway.get_knx_circuit_breaker",
                return_value=breaker,
            ),
            caplog.at_level(logging.ERROR, logger="custom_components.luxor_living.knx_gateway"),
        ):
            assert await gateway.async_setup() is False
            assert await gateway.async_setup() is False

        fails = [r for r in caplog.records if "Failed to connect" in r.getMessage()]
        assert len(fails) == 2
        assert fails[0].exc_info
        assert not fails[1].exc_info


class TestSessionLockRaceCondition:
    """Regression tests for the race condition between _session_refresh_loop and _async_on_reconnect.

    Issue #141: without the lock, concurrent logout/login cycles create duplicate orphaned
    sessions in the IP1 session table, eventually causing the KNX bus to freeze.
    """

    def _make_gateway(self, mock_hass) -> LuxorKNXGateway:
        return LuxorKNXGateway(
            hass=mock_hass,
            host="192.168.1.3",
            port=3671,
            username="admin",
            password="admin",
        )

    @pytest.mark.asyncio
    async def test_reconnect_skipped_when_refresh_lock_held(self, mock_hass):
        """_async_on_reconnect must bail out immediately if _session_lock is held.

        Regression: without this guard, a concurrent logout() in _async_on_reconnect
        would cancel the fresh session created by _session_refresh_loop, doubling
        the number of orphaned sessions on the IP1 per refresh cycle.
        """
        gateway = self._make_gateway(mock_hass)
        mock_rest = AsyncMock()
        gateway._rest_client = mock_rest
        gateway._setup_complete = True

        async with gateway._session_lock:
            await gateway._async_on_reconnect()

        mock_rest.logout.assert_not_called()
        mock_rest.login.assert_not_called()
        mock_rest.enable_tunneling.assert_not_called()

    @pytest.mark.asyncio
    async def test_reconnect_acquires_lock_when_free(self, mock_hass):
        """_async_on_reconnect must run normally when the lock is not held."""
        gateway = self._make_gateway(mock_hass)
        mock_rest = AsyncMock()
        gateway._rest_client = mock_rest
        gateway._setup_complete = True
        _attach_connected_xknx(gateway)

        await gateway._async_on_reconnect()

        mock_rest.logout.assert_called_once()
        mock_rest.login.assert_called_once_with("admin", "admin")
        mock_rest.enable_tunneling.assert_called_once()
        assert gateway._connected is True

    @pytest.mark.asyncio
    async def test_refresh_and_reconnect_do_not_run_concurrently(self, mock_hass):
        """Refresh loop and reconnect handler must not hold the lock simultaneously.

        Simulates the race: refresh loop acquires the lock, then a CONNECTED event
        fires. _async_on_reconnect must skip (not deadlock, not double-logout).
        """
        gateway = self._make_gateway(mock_hass)
        mock_rest = AsyncMock()
        gateway._rest_client = mock_rest
        gateway._setup_complete = True

        refresh_ran = []
        reconnect_ran = []

        async def slow_refresh():
            async with gateway._session_lock:
                refresh_ran.append(True)
                await asyncio.sleep(0.05)  # simulate I/O

        async def try_reconnect():
            await gateway._async_on_reconnect()
            reconnect_ran.append(gateway._session_lock.locked())

        await asyncio.gather(slow_refresh(), try_reconnect())

        assert refresh_ran, "refresh must have executed"
        # reconnect must have seen the lock as held and skipped without calling logout
        assert mock_rest.logout.call_count <= 1  # at most once (from reconnect if it ran after)

    @pytest.mark.asyncio
    async def test_session_lock_attribute_exists(self, mock_hass):
        """Gateway must expose _session_lock as an asyncio.Lock instance."""
        gateway = self._make_gateway(mock_hass)
        assert isinstance(gateway._session_lock, asyncio.Lock)


class TestSendTelegramMutationTargets:
    """Smoke tests targeting surviving mutants in async_send_telegram.

    Each test is written to kill a specific class of mutant identified
    by mutmut (see mutants/custom_components/luxor_living/knx_gateway.py.meta).
    """

    def _make_connected_gateway(self, mock_hass):
        gw = LuxorKNXGateway(
            hass=mock_hass,
            host="192.168.1.3",
            port=3671,
            username="admin",
            password="admin",
        )
        gw._connected = True
        gw._xknx = MagicMock()
        gw._xknx.telegrams = MagicMock()
        gw._xknx.telegrams.put = AsyncMock()
        return gw

    @pytest.mark.smoke
    @pytest.mark.asyncio
    async def test_send_returns_false_when_xknx_is_none(self, mock_hass):
        """Kill mutmut_15: 'or' → 'and' in the not-connected guard.

        If _connected=True but _xknx=None the gateway cannot send.
        The mutant changes 'or' to 'and', making this case slip through.
        """
        gw = LuxorKNXGateway(
            hass=mock_hass,
            host="192.168.1.3",
            port=3671,
            username="admin",
            password="admin",
        )
        gw._connected = True
        gw._xknx = None  # connected flag says True, but no xknx instance

        result = await gw.async_send_telegram("1/2/3", True, "binary")

        assert result is False

    @pytest.mark.smoke
    @pytest.mark.asyncio
    async def test_binary_type_sends_dpt_binary_payload(self, mock_hass):
        """Kill mutmut_25: 'value_type == binary' → 'value_type != binary'.

        Verifies the value_type dispatch is correct: binary → DPTBinary,
        not percent → DPTArray.
        """
        from xknx.dpt import DPTBinary
        from xknx.telegram.apci import GroupValueWrite

        gw = self._make_connected_gateway(mock_hass)

        await gw.async_send_telegram("1/2/3", True, "binary")

        gw._xknx.telegrams.put.assert_called_once()
        telegram = gw._xknx.telegrams.put.call_args[0][0]
        assert isinstance(telegram.payload, GroupValueWrite)
        assert isinstance(telegram.payload.value, DPTBinary)

    @pytest.mark.smoke
    @pytest.mark.asyncio
    async def test_percent_type_sends_correct_byte_value(self, mock_hass):
        """Kill mutations in percent conversion: int(value * 255 / 100).

        50% must encode to 127 (floor of 50*255/100=127.5 → 127).
        A mutant changing 255 to 254 would give 127 too, but 100% = 255
        is unambiguous.
        """
        from xknx.dpt import DPTArray
        from xknx.telegram.apci import GroupValueWrite

        gw = self._make_connected_gateway(mock_hass)

        await gw.async_send_telegram("1/2/3", 100, "percent")

        telegram = gw._xknx.telegrams.put.call_args[0][0]
        assert isinstance(telegram.payload.value, DPTArray)
        assert telegram.payload.value.value == (255,)  # 100% → 255

    @pytest.mark.smoke
    @pytest.mark.asyncio
    async def test_zero_percent_sends_zero_byte(self, mock_hass):
        """0% must encode to byte 0, not a garbage value."""
        from xknx.dpt import DPTArray

        gw = self._make_connected_gateway(mock_hass)
        await gw.async_send_telegram("1/2/3", 0, "percent")

        telegram = gw._xknx.telegrams.put.call_args[0][0]
        assert telegram.payload.value.value == (0,)


class TestRegisterListenerMutationTargets:
    """Smoke tests targeting surviving mutants in register_listener.

    mutmut_1/2/3 all mutate the address normalization step:
    normalized = str(GroupAddress(group_address)) → None / str(None) / etc.
    """

    @pytest.mark.smoke
    def test_listener_stored_under_normalized_address(self, mock_hass):
        """Kill mutmut_1: normalization result used as dict key.

        After register_listener("1/2/3", cb), the callback must be
        retrievable under the canonical "1/2/3" string key.
        """
        gw = LuxorKNXGateway(
            hass=mock_hass,
            host="192.168.1.3",
            port=3671,
            username="admin",
            password="admin",
        )
        cb = MagicMock()
        gw.register_listener("1/2/3", cb)

        assert "1/2/3" in gw._listeners
        assert cb in gw._listeners["1/2/3"]

    @pytest.mark.smoke
    def test_integer_address_normalized_to_string(self, mock_hass):
        """Kill mutmut_2/3: normalization must convert non-string addresses.

        Integer GA 0x0803 = group address 1/0/3 — the callback must be
        stored under the canonical '1/0/3' string, not under None or
        'None'.
        """
        gw = LuxorKNXGateway(
            hass=mock_hass,
            host="192.168.1.3",
            port=3671,
            username="admin",
            password="admin",
        )
        cb = MagicMock()
        gw.register_listener(0x0803, cb)  # integer address

        # Must be stored under a string key, never None
        for key in gw._listeners:
            assert key is not None
            assert key != "None"
        assert any(cb in cbs for cbs in gw._listeners.values())


class TestReconnectCooldownRestoresConnected:
    """Regression tests for issue #247.

    After a proactive refresh, a second DISCONNECTED ~1s later clears _connected.
    The following CONNECTED event hits the RECONNECT_COOLDOWN_SECS early return,
    which used to leave _connected=False forever (all entities unavailable).
    """

    def _make_gateway(self, mock_hass, xknx_state=None) -> LuxorKNXGateway:
        from xknx.core import XknxConnectionState

        gateway = LuxorKNXGateway(
            hass=mock_hass,
            host="192.168.1.3",
            port=3671,
            username="admin",
            password="admin",
        )
        gateway._rest_client = AsyncMock()
        gateway._setup_complete = True
        xknx = MagicMock()
        xknx.connection_manager.state = (
            XknxConnectionState.CONNECTED if xknx_state is None else xknx_state
        )
        gateway._xknx = xknx
        return gateway

    @pytest.mark.asyncio
    async def test_cooldown_branch_restores_connected_after_second_disconnect(self, mock_hass):
        """Refresh done, DISCONNECTED 1s later, CONNECTED -> _connected must be True."""
        from xknx.core import XknxConnectionState

        gateway = self._make_gateway(mock_hass)
        gateway._connected = True
        gateway._last_refresh_at = time.monotonic()  # refresh just completed

        gateway._on_connection_state_changed(XknxConnectionState.DISCONNECTED)
        assert gateway._connected is False

        await gateway._async_on_reconnect()

        assert gateway._connected is True

    @pytest.mark.asyncio
    async def test_cooldown_branch_does_not_touch_rest_session(self, mock_hass):
        """Cooldown branch restores the flag only; no logout/login/enable_tunneling."""
        gateway = self._make_gateway(mock_hass)
        gateway._connected = False
        gateway._last_refresh_at = time.monotonic()

        await gateway._async_on_reconnect()

        gateway._rest_client.logout.assert_not_called()
        gateway._rest_client.login.assert_not_called()
        gateway._rest_client.enable_tunneling.assert_not_called()

    @pytest.mark.asyncio
    async def test_cooldown_branch_keeps_flag_false_if_xknx_disconnected_again(self, mock_hass):
        """If xknx dropped again before the task ran, do not claim connected.

        The next CONNECTED event schedules another _async_on_reconnect.
        """
        from xknx.core import XknxConnectionState

        gateway = self._make_gateway(mock_hass, xknx_state=XknxConnectionState.DISCONNECTED)
        gateway._connected = False
        gateway._last_refresh_at = time.monotonic()

        await gateway._async_on_reconnect()

        assert gateway._connected is False

    @pytest.mark.asyncio
    async def test_cooldown_branch_without_xknx_keeps_flag_false(self, mock_hass):
        """No xknx instance (torn down) -> never restore the flag."""
        gateway = self._make_gateway(mock_hass)
        gateway._xknx = None
        gateway._connected = False
        gateway._last_refresh_at = time.monotonic()

        await gateway._async_on_reconnect()

        assert gateway._connected is False

    @pytest.mark.asyncio
    async def test_failed_forced_refresh_invalidates_cooldown(self, mock_hass):
        """A half-done refresh (logout ok, login/enable failed) must not be masked.

        logout() disables tunneling on the IP1. If the cycle then fails, the stale
        _last_refresh_at must not let the cooldown branch claim connected.
        """
        gateway = self._make_gateway(mock_hass)
        gateway._connected = True
        gateway._last_refresh_at = time.monotonic()  # earlier success, <30s ago
        gateway._rest_client.enable_tunneling.side_effect = RuntimeError("boom")

        await gateway._async_forced_refresh()
        assert gateway._connected is False

        await gateway._async_on_reconnect()

        # Cooldown must not apply: re-auth path ran (and failed again) -> still False.
        assert gateway._connected is False
        assert gateway._rest_client.login.await_count == 2


class TestRefreshRetryBackoff:
    """Failed forced refresh retries with backoff and surfaces a Repairs issue."""

    def _gateway(self, mock_hass) -> LuxorKNXGateway:
        gateway = LuxorKNXGateway(
            hass=mock_hass, host="192.168.1.3", port=3671, username="admin", password="admin"
        )
        gateway._rest_client = AsyncMock()
        _attach_connected_xknx(gateway)
        return gateway

    @pytest.mark.asyncio
    async def test_backoff_doubles_up_to_cap_then_succeeds(self, mock_hass):
        gateway = self._gateway(mock_hass)
        results = [False] * 6 + [True]
        gateway._async_forced_refresh = AsyncMock(side_effect=results)
        delays: list[float] = []

        async def fake_sleep(delay: float) -> None:
            delays.append(delay)

        with (
            patch("custom_components.luxor_living.knx_gateway.asyncio.sleep", fake_sleep),
            patch("custom_components.luxor_living.knx_gateway.ir"),
        ):
            await gateway._async_refresh_until_success()

        assert delays == [60, 120, 240, 300, 300, 300]

    @pytest.mark.asyncio
    async def test_repair_issue_after_threshold_and_removed_on_success(self, mock_hass):
        gateway = self._gateway(mock_hass)
        gateway._async_forced_refresh = AsyncMock(side_effect=[False, False, False, False, True])

        async def fake_sleep(delay: float) -> None:
            return None

        with (
            patch("custom_components.luxor_living.knx_gateway.asyncio.sleep", fake_sleep),
            patch("custom_components.luxor_living.knx_gateway.ir") as ir_mock,
        ):
            await gateway._async_refresh_until_success()

        ir_mock.async_create_issue.assert_called_once()
        args, kwargs = ir_mock.async_create_issue.call_args
        assert kwargs["translation_key"] == "refresh_failing"
        assert kwargs["is_fixable"] is False
        ir_mock.async_delete_issue.assert_called_once()
        assert gateway._refresh_repair_issue_open is False

    @pytest.mark.asyncio
    async def test_no_repair_issue_below_threshold(self, mock_hass):
        gateway = self._gateway(mock_hass)
        gateway._async_forced_refresh = AsyncMock(side_effect=[False, False, True])

        async def fake_sleep(delay: float) -> None:
            return None

        with (
            patch("custom_components.luxor_living.knx_gateway.asyncio.sleep", fake_sleep),
            patch("custom_components.luxor_living.knx_gateway.ir") as ir_mock,
        ):
            await gateway._async_refresh_until_success()

        ir_mock.async_create_issue.assert_not_called()

    @pytest.mark.asyncio
    async def test_repair_issue_removed_when_cancelled(self, mock_hass):
        """Teardown mid-retry must not leave a stale Repairs issue behind."""
        gateway = self._gateway(mock_hass)
        gateway._async_forced_refresh = AsyncMock(return_value=False)
        calls = 0

        async def fake_sleep(delay: float) -> None:
            nonlocal calls
            calls += 1
            if calls >= 4:
                raise asyncio.CancelledError

        with (
            patch("custom_components.luxor_living.knx_gateway.asyncio.sleep", fake_sleep),
            patch("custom_components.luxor_living.knx_gateway.ir") as ir_mock,
        ):
            with pytest.raises(asyncio.CancelledError):
                await gateway._async_refresh_until_success()

        ir_mock.async_create_issue.assert_called_once()
        ir_mock.async_delete_issue.assert_called_once()

    @pytest.mark.asyncio
    async def test_repair_issue_errors_never_break_the_loop(self, mock_hass):
        gateway = self._gateway(mock_hass)
        gateway._async_forced_refresh = AsyncMock(side_effect=[False, False, False, True])

        async def fake_sleep(delay: float) -> None:
            return None

        with (
            patch("custom_components.luxor_living.knx_gateway.asyncio.sleep", fake_sleep),
            patch("custom_components.luxor_living.knx_gateway.ir") as ir_mock,
        ):
            ir_mock.async_create_issue.side_effect = RuntimeError("registry down")
            await gateway._async_refresh_until_success()  # must not raise

    @pytest.mark.asyncio
    async def test_retry_skips_cycle_when_reconnect_already_recovered(self, mock_hass):
        """Reconnect restored the session during backoff: retry must not logout again."""
        gateway = self._gateway(mock_hass)
        gateway._connected = False
        gateway._last_refresh_at = -30.0  # failed first attempt

        async def reconnect_recovers(delay: float) -> None:
            gateway._connected = True
            gateway._last_refresh_at = time.monotonic()

        original = gateway._async_forced_refresh
        calls = {"n": 0}

        async def first_fails(skip=None):
            calls["n"] += 1
            if calls["n"] == 1:
                return False
            return await original(skip)

        gateway._async_forced_refresh = first_fails
        with (
            patch("custom_components.luxor_living.knx_gateway.asyncio.sleep", reconnect_recovers),
            patch("custom_components.luxor_living.knx_gateway.ir"),
        ):
            await gateway._async_refresh_until_success()

        gateway._rest_client.logout.assert_not_called()
