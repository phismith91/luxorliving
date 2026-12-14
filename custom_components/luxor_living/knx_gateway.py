"""KNX Gateway Manager for LUXORliving IP1 with REST API Authentication."""

from __future__ import annotations

import asyncio
import logging
import time
from collections import defaultdict, deque
from datetime import datetime
from typing import Any, Callable, cast

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.util.ssl import SSLCipherList
from xknx import XKNX
from xknx.core import XknxConnectionState
from xknx.dpt import DPTArray, DPTBinary
from xknx.dpt.dpt_9 import DPT2ByteFloat
from xknx.io import ConnectionConfig, ConnectionType
from xknx.telegram import Telegram
from xknx.telegram.address import GroupAddress
from xknx.telegram.apci import GroupValueRead, GroupValueResponse, GroupValueWrite

from .circuit_breaker import CircuitBreakerOpenException, get_knx_circuit_breaker
from .const import (
    CAUTIOUS_READ_REQUEST_INTERVAL,
    CAUTIOUS_TRAFFIC_PERIOD,
    DOMAIN,
    INITIAL_READ_REQUEST_INTERVAL,
    NOT_CONNECTED_LOG_INTERVAL,
    OUTGOING_QUEUE_BACKPRESSURE_LIMIT,
    READ_DEGRADE_COOLDOWN,
    READ_DEGRADE_ERROR_THRESHOLD,
    READ_DEGRADE_WINDOW,
    READ_REQUEST_INTERVAL,
    RECONNECT_COOLDOWN_SECS,
    RECONNECT_FAILURE_THRESHOLD,
    RECONNECT_FAILURE_WINDOW,
    RECOVERY_READ_QUIET_PERIOD,
    REFRESH_REPAIR_THRESHOLD,
    SESSION_REFRESH_INTERVAL,
    SESSION_REFRESH_RETRY_INTERVAL,
    SESSION_REFRESH_RETRY_MAX_INTERVAL,
    XKNX_INTERFACE_STOP_TIMEOUT,
    XKNX_STOP_TIMEOUT,
    ZOMBIE_CHECK_INTERVAL,
    ZOMBIE_ERROR_THRESHOLD,
    ZOMBIE_RECONNECT_COOLDOWN,
    ZOMBIE_RECOVERY_RETRY_INTERVAL,
    ZOMBIE_RECOVERY_TIMEOUT,
)
from .rest_client import AuthenticationError, BAOSRestClient, TunnelingError

_LOGGER = logging.getLogger(__name__)

# Auto-discovery configuration
DISCOVERY_MIN_SAMPLES = 3  # Minimum stable readings before creating sensor
DISCOVERY_VALUE_TOLERANCE = 0.5  # Maximum value deviation for stability
DISCOVERY_MAX_CANDIDATES_PER_ADDRESS = 20  # Prevent memory leak: max samples per address
DISCOVERY_DEBOUNCE_DELAY = 2.0  # Seconds to wait before triggering reload (batch discoveries)


# Command roles an actuator listens on. A read on an address that several
# actuators share as command target makes them all answer, and some actuators
# treat that answer as a new command (#217: every light switched off).
_COMMAND_ROLES = frozenset({"OnOff", "SchaltenOnOff", "Dimmen%", "UpDown", "StepStop"})
# Central functions: dangerous to read even if only one actuator is mapped.
_CENTRAL_ROLES = frozenset({"ZentralAus", "Panik"})


def compute_no_read_addresses(entities: Any) -> set[str]:
    """Return group addresses that must never be read.

    That is every central-function address plus every command address shared by
    two or more actuators (group switches). Sensor entities are ignored, they only
    listen. An actuator's own, unshared command address stays readable because
    lights without a status address fall back to it for their initial state.
    """
    users: dict[str, set[str]] = defaultdict(set)
    blocked: set[str] = set()
    for entity in entities:
        if entity.platform == Platform.BINARY_SENSOR:
            continue
        for role, address in entity.datapoints.items():
            if not isinstance(address, int):
                continue
            ga = str(GroupAddress(address))
            if role in _CENTRAL_ROLES:
                blocked.add(ga)
            elif role in _COMMAND_ROLES or role.endswith("/OnOff"):
                users[ga].add(entity.unique_id)
    blocked.update(ga for ga, owners in users.items() if len(owners) > 1)
    return blocked


class LuxorKNXGateway:
    """
    Manages KNX/IP connection to LUXORliving IP1 Gateway.

    Requires REST API authentication to enable KNX Tunneling:
    1. REST Login → Session Token
    2. PUT /rest/device/authtunneling {"enabled": true}
    3. KNX Tunneling connection
    4. On shutdown: Logout → Tunneling auto-deactivated
    """

    def __init__(
        self,
        hass: HomeAssistant,
        host: str,
        port: int,
        username: str,
        password: str,
        http_port: int = 80,
        connection_type: str = "tunneling",
        simulation_mode: bool = False,
        discovery_timeout: float = DISCOVERY_DEBOUNCE_DELAY,
    ) -> None:
        """Initialize the KNX gateway."""
        self.hass = hass
        self.host = host
        self.port = port
        self.username = username
        self.password = password
        self.http_port = http_port
        self.simulation_mode = simulation_mode
        self.discovery_timeout = discovery_timeout

        self._xknx: XKNX | None = None
        self._rest_client: BAOSRestClient | None = None
        self._listeners: dict[str, list[Callable]] = {}
        self._connected = False
        self._tunneling_enabled = False
        self._setup_complete = False  # Guards reconnect handler against initial-connect events
        self._unregister_connection_cb: Callable[[], None] | None = None
        self._session_refresh_task: asyncio.Task | None = None
        self._refresh_repair_issue_open = False  # Repairs issue 'refresh_failing' is shown
        self._session_lock = asyncio.Lock()  # Prevents concurrent REST session operations
        self._reconnect_failures: list[float] = (
            []
        )  # monotonic timestamps of recent DISCONNECTED events
        self._last_refresh_at: float = 0.0  # monotonic time of last successful REST refresh
        self._last_not_connected_log_at: float = 0.0  # rate-limit "not connected" ERROR logs
        self._zombie_watchdog_task: asyncio.Task | None = None
        self._last_cemi_error_count: int = 0  # cemi_count_outgoing_error at last watchdog check
        self._last_cemi_incoming_count: int = 0  # cemi_count_incoming at last watchdog check
        self._last_telegram_received_at: float = 0.0  # monotonic time of last incoming telegram
        self._last_zombie_reconnect_at: float = (
            -ZOMBIE_RECONNECT_COOLDOWN
        )  # monotonic time of last zombie-triggered reconnect ("never" — must not
        # collide with a low time.monotonic() value on a freshly booted host)
        self._zombie_recover_task: asyncio.Task | None = None
        self._recovery_retry_task: asyncio.Task | None = None
        self._last_connect_error: str | None = None  # dedupe repeated connect-failure tracebacks
        self._initial_read_pending: set[str] = set()  # Track pending initial reads
        self._read_lock = asyncio.Lock()
        self._last_read_sent_at: float = 0.0
        self._adaptive_cemi_error_count: int = 0
        self._read_degraded_until: float = 0.0
        self._read_quiet_until: float = 0.0
        self._cautious_reads_until: float = 0.0
        self._traffic_mode: str = "normal"
        self._recent_confirmation_errors: deque[float] = deque()
        self._read_timestamps: deque[float] = deque()
        self._write_timestamps: deque[float] = deque()
        self._read_reason_timestamps: defaultdict[str, deque[float]] = defaultdict(deque)
        self._write_reason_timestamps: defaultdict[str, deque[float]] = defaultdict(deque)
        self._read_reason_totals: defaultdict[str, int] = defaultdict(int)
        self._write_reason_totals: defaultdict[str, int] = defaultdict(int)
        self._disconnect_timestamps: deque[float] = deque()
        self._zombie_recovery_timestamps: deque[float] = deque()
        self._reads_sent_total: int = 0
        self._writes_sent_total: int = 0
        self._reads_skipped_not_connected_total: int = 0
        self._reads_skipped_backpressure_total: int = 0
        self._reads_skipped_degraded_total: int = 0
        self._reads_skipped_quiet_phase_total: int = 0
        self._initial_reads_started_total: int = 0
        self._initial_reads_deduplicated_total: int = 0
        self._teardown_dropped_telegrams_total: int = 0
        self._max_outgoing_backlog: int = 0
        self._max_reads_per_10_seconds: int = 0
        self._max_writes_per_10_seconds: int = 0
        self._last_disconnect_snapshot: dict[str, Any] | None = None
        self._last_zombie_snapshot: dict[str, Any] | None = None
        self._ga_label_map: dict[str, list[str]] = {}
        self._ia_label_map: dict[str, list[str]] = {}
        self._ga_sensor_type_map: dict[str, str] = {}  # {address: sensor_type} for known entities

        # Auto-discovery state
        self._discovered_sensors: dict[str, dict[str, Any]] = {}  # {address: sensor_info}
        self._discovery_candidates: dict[str, list[tuple[float, datetime]]] = defaultdict(
            list
        )  # {address: [(value, timestamp)]}
        self._discovery_callbacks: list[Callable[[dict], None]] = (
            []
        )  # Notify when new sensor discovered
        self._known_addresses: set[str] = set()  # Known LXP addresses to exclude from discovery
        self._no_read_addresses: set[str] = set()  # Shared command addresses, never read (#217)
        self._pending_discoveries: list[dict[str, Any]] = []  # Batch discoveries for debouncing
        self._debounce_task: asyncio.Task | None = None  # Debounce reload task

        # Map connection type string to XKNX enum
        self._connection_type = (
            ConnectionType.TUNNELING
            if connection_type.lower() == "tunneling"
            else ConnectionType.ROUTING
        )

        _LOGGER.info(
            "Initializing LUXORliving KNX Gateway: %s:%s (mode: %s, simulation: %s)",
            host,
            port,
            connection_type,
            simulation_mode,
        )

    async def async_setup(self) -> bool:
        """
        Set up the KNX connection with REST API authentication.

        Steps:
        1. REST API Login
        2. Enable KNX Tunneling
        3. Connect KNX

        Returns:
            True if setup was successful
        """
        if self.simulation_mode:
            _LOGGER.warning("KNX Gateway in SIMULATION MODE - no real communication")
            self._connected = True
            return True

        circuit_breaker = get_knx_circuit_breaker()

        async def _setup_knx_connection():
            # Step 1: REST API Login (only for tunneling)
            if self._connection_type == ConnectionType.TUNNELING:
                _LOGGER.debug("Step 1/3: REST API Login...")

                # Create REST client and enter async context. Inject HA's shared
                # session configured for the IP1's legacy TLS (no cert verify +
                # @SECLEVEL=0 via SSLCipherList.INSECURE) — see _make_ssl_context.
                session = async_get_clientsession(
                    self.hass, verify_ssl=False, ssl_cipher=SSLCipherList.INSECURE
                )
                self._rest_client = BAOSRestClient(self.host, port=self.http_port, session=session)
                await self._rest_client.__aenter__()

                try:
                    await self._rest_client.login(self.username, self.password)
                    _LOGGER.debug("REST API login successful")
                except AuthenticationError as err:
                    _LOGGER.error("Authentication failed: %s", err)
                    await self._rest_client.__aexit__(None, None, None)
                    self._rest_client = None
                    raise err  # Re-raise to trigger circuit breaker

                # Step 2: Flush stale IP1 tunneling sessions, then enable.
                # disable_tunneling() is a global device-level call that releases
                # ALL occupied slots regardless of which client holds them — this
                # clears sessions left by a previous HA instance that crashed
                # without a clean logout. Risk: briefly disconnects LuxorPlay if
                # it holds the slot, but it reconnects automatically and this is
                # far preferable to a full IP1 lockup from slot exhaustion.
                await self._log_slot_status("startup")
                _LOGGER.debug("Step 2/3: Flushing stale tunneling sessions...")
                await self._rest_client.disable_tunneling()
                _LOGGER.debug("Step 2/3: Enabling KNX Tunneling...")
                try:
                    await self._rest_client.enable_tunneling()
                    self._tunneling_enabled = True
                    _LOGGER.debug("KNX Tunneling enabled")
                except TunnelingError as err:
                    _LOGGER.error("Failed to enable tunneling: %s", err)
                    await self._rest_client.__aexit__(None, None, None)
                    self._rest_client = None
                    raise err  # Re-raise to trigger circuit breaker

            # Step 3: Connect KNX
            _LOGGER.debug("Step 3/3: Connecting KNX...")

            # Configure connection BEFORE creating XKNX instance
            connection_config = ConnectionConfig(
                connection_type=self._connection_type,
                gateway_ip=self.host,
                gateway_port=self.port,
                auto_reconnect=True,
                auto_reconnect_wait=3,
            )

            # Create XKNX instance with connection config
            self._xknx = XKNX(connection_config=connection_config)

            # Start XKNX with configured connection
            await self._xknx.start()

            # Register telegram callback (wrap async callback)
            def _sync_callback(telegram: Telegram) -> None:
                """Sync wrapper for async telegram callback."""
                self.hass.async_create_task(self._telegram_received_callback(telegram))

            self._xknx.telegram_queue.register_telegram_received_cb(_sync_callback)

            # Register connection-state callback AFTER start() so the initial
            # CONNECTED event is not mistaken for a reconnect.
            self._unregister_connection_cb = (
                self._xknx.connection_manager.register_connection_state_changed_cb(
                    self._on_connection_state_changed
                )
            )

            self._connected = True
            self._setup_complete = True  # Reconnect handler is now active

            if self._connection_type == ConnectionType.TUNNELING:
                self._session_refresh_task = asyncio.create_task(
                    self._session_refresh_loop(),
                    name="luxor_session_refresh",
                )
                _LOGGER.debug(
                    "Session refresh loop started (interval %ds)", SESSION_REFRESH_INTERVAL
                )
                self._last_cemi_error_count = (
                    self._xknx.connection_manager.cemi_count_outgoing_error
                )
                self._last_cemi_incoming_count = self._xknx.connection_manager.cemi_count_incoming
                self._adaptive_cemi_error_count = self._last_cemi_error_count
                self._recent_confirmation_errors.clear()
                self._zombie_watchdog_task = asyncio.create_task(
                    self._zombie_watchdog_loop(),
                    name="luxor_zombie_watchdog",
                )
                _LOGGER.debug(
                    "Zombie watchdog started (check interval %ds, threshold %d)",
                    ZOMBIE_CHECK_INTERVAL,
                    ZOMBIE_ERROR_THRESHOLD,
                )

            _LOGGER.info(
                "Successfully connected to KNX Gateway %s:%s (%s mode)",
                self.host,
                self.port,
                self._connection_type.name,
            )

            return True

        try:
            return cast(bool, await circuit_breaker.call(_setup_knx_connection))
        except CircuitBreakerOpenException as e:
            _LOGGER.error("KNX connection rejected by circuit breaker: %s", e)
            self._connected = False
            return False
        except Exception as err:
            # Full traceback only for a new error message — the 60s retry
            # loop otherwise repeats the identical traceback dozens of times
            # (42x E_NO_MORE_CONNECTIONS in the reporter's 2026-08-14 log).
            err_text = str(err)
            _LOGGER.error(
                "Failed to connect to KNX Gateway: %s",
                err,
                exc_info=err_text != self._last_connect_error,
            )
            self._last_connect_error = err_text
            self._connected = False

            # Cleanup REST session on failure
            if self._rest_client:
                try:
                    await self._rest_client.logout()
                except Exception as err:
                    _LOGGER.debug("Error during REST logout cleanup: %s", err)

            return False

    async def _cancel_task(self, task: asyncio.Task | None) -> None:
        """Cancel a background task if still running and await its cancellation."""
        if task and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

    async def async_disconnect(self) -> None:
        """
        Disconnect from KNX gateway and cleanup REST session.

        NOTE: Logout automatically deactivates tunneling!
        """
        # Reject new outgoing telegrams FIRST — xknx.stop() joins the telegram
        # queue, and with _connected still True entity polling keeps refilling
        # that queue during teardown, so on a zombie tunnel (consumer drains
        # ~1 telegram/3s via confirmation timeout) stop() never returns.
        self._connected = False

        # Stop reconnect handler before disconnecting so it doesn't fire during teardown
        self._setup_complete = False
        if self._unregister_connection_cb:
            self._unregister_connection_cb()
            self._unregister_connection_cb = None

        # Disconnect KNX
        if self._xknx and not self.simulation_mode:
            # Drop the queued backlog so stop()'s queue-joins return promptly.
            # Safe to discard: the tunnel is being torn down, every pending
            # telegram would only burn its ~3s confirmation timeout anyway.
            # BOTH queues matter: xknx moves outgoing telegrams from
            # `telegrams` straight into `telegram_queue.outgoing_queue`,
            # where the rate limiter drains ~1/3s on a zombie tunnel — by
            # teardown time nearly the whole backlog has migrated there
            # (2026-08-14 logs: ~80min of queued reads per leaked instance).
            dropped = self._drain_queue(getattr(self._xknx, "telegrams", None))
            dropped += self._drain_queue(
                getattr(getattr(self._xknx, "telegram_queue", None), "outgoing_queue", None)
            )
            if dropped:
                self._teardown_dropped_telegrams_total += dropped
                _LOGGER.warning("Dropped %d queued outgoing telegrams during teardown", dropped)
            try:
                await asyncio.wait_for(self._xknx.stop(), timeout=XKNX_STOP_TIMEOUT)
                _LOGGER.info("Disconnected from KNX Gateway")
            except asyncio.TimeoutError:
                # Never abandon a live instance: heartbeat, auto-reconnect
                # task, and transport would keep running and (re)grabbing an
                # IP1 tunnel slot forever — 8 leaked instances occupied ALL
                # slots on the reporter's 2026-08-14 logs (E_NO_MORE_CONNECTIONS on
                # every reconnect until physical restart). Force-close the
                # tunnel: DisconnectRequest + reconnect-task stop + transport
                # close, freeing the slot device-side.
                _LOGGER.error(
                    "xknx stop timed out after %ss — force-closing tunnel interface",
                    XKNX_STOP_TIMEOUT,
                )
                try:
                    await asyncio.wait_for(
                        self._xknx.knxip_interface.stop(),
                        timeout=XKNX_INTERFACE_STOP_TIMEOUT,
                    )
                    _LOGGER.warning("Tunnel interface force-closed — IP1 slot released")
                except Exception as err:
                    _LOGGER.error(
                        "Tunnel interface force-close failed (%s) — IP1 slot may stay "
                        "occupied until the next disable_tunneling flush",
                        err,
                    )
            except Exception as err:
                _LOGGER.error("Error disconnecting from KNX: %s", err)

        # Logout from REST API (deactivates tunneling)
        if self._rest_client:
            try:
                # Properly exit async context (calls logout + closes session)
                await self._rest_client.__aexit__(None, None, None)
                _LOGGER.info("Logged out from REST API (tunneling auto-deactivated)")
            except Exception as err:
                _LOGGER.error("Error logging out from REST API: %s", err)
            finally:
                self._rest_client = None

        # Cancel session refresh loop
        await self._cancel_task(self._session_refresh_task)
        self._session_refresh_task = None

        # Cancel zombie watchdog loop
        await self._cancel_task(self._zombie_watchdog_task)
        self._zombie_watchdog_task = None

        # Cancel a pending zombie-recovery retry loop
        await self._cancel_task(self._recovery_retry_task)
        self._recovery_retry_task = None

        # Cancel pending debounce task so no orphaned coroutines remain
        if self._debounce_task and not self._debounce_task.done():
            self._debounce_task.cancel()
        self._debounce_task = None

        self._connected = False
        self._tunneling_enabled = False
        self._xknx = None

    @staticmethod
    def _drain_queue(queue: Any) -> int:
        """Empty an asyncio.Queue, keeping its join() accounting balanced."""
        if queue is None:
            return 0
        dropped = 0
        try:
            for _ in range(queue.qsize()):
                queue.get_nowait()
                queue.task_done()
                dropped += 1
        except Exception:  # pragma: no cover - defensive, queue may be mocked
            _LOGGER.debug("Queue drain aborted while tearing down mocked queue", exc_info=True)
        return dropped

    async def async_disconnect_for_unload(self) -> None:
        """Disconnect for integration unload, serialized against zombie recovery.

        Cancels any pending or in-flight _async_zombie_recover() task first —
        without this, a recovery task created but not yet holding
        _session_lock could still win the lock after this method's own
        disconnect finishes, silently re-establishing a connection and
        background tasks after HA already considers the entry unloaded.
        Then acquires _session_lock for the disconnect itself so it can't
        interleave with a recovery that was already mid-flight (had already
        acquired the lock before this method got a chance to cancel it —
        cancelling it here just unblocks it faster; the lock ensures
        correctness either way).
        """
        await self._cancel_task(self._zombie_recover_task)

        async with self._session_lock:
            await self.async_disconnect()

    async def _session_refresh_loop(self) -> None:
        """Periodically re-authenticate to prevent IP1 session-table saturation.

        The IP1 gateway accumulates stale tunneling sessions until the KNX bus
        freezes (typically 24-72 h).  Proactively cycling the REST session every
        SESSION_REFRESH_INTERVAL keeps the table clean even when XKNX never
        detects a disconnect.

        Uses _session_lock to prevent a race with _async_on_reconnect: without
        the lock, logout() here causes xknx to reconnect which triggers another
        logout/login cycle concurrently, creating 2+ orphaned sessions per cycle.
        """
        try:
            while True:
                await asyncio.sleep(SESSION_REFRESH_INTERVAL)
                if not self._rest_client or self.simulation_mode:
                    continue
                _LOGGER.warning(
                    "Proactive session refresh — cycling REST auth to prevent gateway lockup"
                )
                try:
                    await self._async_refresh_until_success()
                except Exception as err:
                    _LOGGER.error(
                        "Proactive session refresh failed (will retry in %ds): %s",
                        SESSION_REFRESH_INTERVAL,
                        err,
                    )
        except asyncio.CancelledError:
            _LOGGER.debug("Session refresh loop cancelled")
            raise

    async def _log_slot_status(self, context: str) -> None:
        """Log IP1 tunneling slot saturation — diagnostic only, never raises.

        WARNING (visible in default HA logs) when slots are already at/over
        capacity — that's the state that precedes a bus freeze. DEBUG
        otherwise, so healthy runs don't spam the log. A failing query is
        itself logged at WARNING: on 2026-07-07 the IP1's REST port died
        alongside the tunnel, so "REST unreachable at detection time" is a
        diagnostic answer, not noise.
        """
        if not self._rest_client:
            return  # simulation mode / mid-teardown — nothing to query
        try:
            status = await self._rest_client.get_tunneling_status()
            connected = status.get("connectedClients", "?")
            max_slots = status.get("maxSlots", "?")
            saturated = (
                isinstance(connected, int)
                and isinstance(max_slots, int)
                and (connected >= max_slots)
            )
            log = _LOGGER.warning if saturated else _LOGGER.debug
            log(
                "IP1 tunneling slots before flush (%s): %s/%s connected",
                context,
                connected,
                max_slots,
            )
        except Exception as err:  # diagnostic only, never raises to the caller
            _LOGGER.warning("IP1 slot status query failed (%s): %s", context, err)

    async def _async_forced_refresh(self, skip_if_recovered_since: float | None = None) -> bool:
        """Proactive REST refresh regardless of xknx connection state.

        Used by both the periodic timer and the reconnect-failure watchdog.
        Acquires _session_lock to prevent concurrent REST cycles.

        Includes the same disable_tunneling() global flush as the initial
        connect() — without it this only cycles our own session and never
        clears slots orphaned by other clients (a crashed prior HA instance,
        LuxorPlay) that accumulate during a long uptime and freeze the bus
        between restarts, which defeats the point of a periodic self-heal.
        """
        if not self._rest_client or self.simulation_mode:
            return True  # nothing to refresh
        async with self._session_lock:
            # Retry caller: _async_on_reconnect may have restored the session while
            # we slept; cycling it again would drop the recovered tunnel.
            if (
                skip_if_recovered_since is not None
                and self._last_refresh_at >= skip_if_recovered_since
                and self._connected
            ):
                return True
            try:
                await self._rest_client.logout()
                await self._rest_client.login(self.username, self.password)
                await self._log_slot_status("periodic refresh")
                await self._rest_client.disable_tunneling()
                await self._rest_client.enable_tunneling()
                # xknx may have dropped (the refresh itself makes the IP1 send a
                # DisconnectRequest) while we were awaiting REST: only claim
                # connected if the tunnel is up now. A later CONNECTED event
                # restores the flag via _async_on_reconnect.
                self._connected = self._xknx_is_connected()
                self._last_refresh_at = time.monotonic()
                self._arm_recovery_read_protection("forced_refresh")
                _LOGGER.warning("REST session refresh complete (host=%s)", self.host)
                return True
            except Exception as err:
                # Fire-and-forget task: never let the exception escape unhandled.
                self._connected = False
                # logout() already disabled tunneling on the IP1: a half-done cycle
                # must not count as "recent refresh" for the reconnect cooldown.
                self._last_refresh_at = -RECONNECT_COOLDOWN_SECS
                _LOGGER.error(
                    "REST session refresh failed (host=%s): %s — "
                    "reload the integration if the gateway remains unreachable",
                    self.host,
                    err,
                )
                return False

    async def _async_refresh_until_success(self) -> None:
        """Run a forced refresh, retrying with backoff after a failure.

        A failed cycle has already run logout() (tunneling off on the IP1) and
        left entities unavailable; waiting for the next 4 h cycle would keep
        them dead for hours. Retries until it succeeds, backing off from
        SESSION_REFRESH_RETRY_INTERVAL to SESSION_REFRESH_RETRY_MAX_INTERVAL so
        a dead gateway is not hammered. After REFRESH_REPAIR_THRESHOLD
        consecutive failures a Repairs issue tells the user in the HA UI; it is
        removed on success. Cancellation (teardown) ends the loop.
        """
        failures = 0
        started = time.monotonic()
        try:
            while not await self._async_forced_refresh(started if failures else None):
                failures += 1
                if failures == REFRESH_REPAIR_THRESHOLD:
                    self._set_refresh_repair_issue(True)
                delay = min(
                    SESSION_REFRESH_RETRY_INTERVAL * 2 ** (failures - 1),
                    SESSION_REFRESH_RETRY_MAX_INTERVAL,
                )
                await asyncio.sleep(delay)
        finally:
            if self._refresh_repair_issue_open:
                self._set_refresh_repair_issue(False)

    def _set_refresh_repair_issue(self, active: bool) -> None:
        """Create/remove the 'refresh keeps failing' Repairs issue. Never raises."""
        issue_id = f"refresh_failing_{self.host}"
        try:
            if active:
                ir.async_create_issue(
                    self.hass,
                    DOMAIN,
                    issue_id,
                    is_fixable=False,
                    severity=ir.IssueSeverity.WARNING,
                    translation_key="refresh_failing",
                    translation_placeholders={"host": str(self.host)},
                )
                self._refresh_repair_issue_open = True
            else:
                ir.async_delete_issue(self.hass, DOMAIN, issue_id)
                self._refresh_repair_issue_open = False
        except Exception as err:  # UI hint only, must never break the refresh loop
            _LOGGER.debug("Could not update refresh repair issue: %s", err)

    def _xknx_is_connected(self) -> bool:
        """True if an xknx instance exists and currently reports CONNECTED."""
        xknx = self._xknx
        return xknx is not None and xknx.connection_manager.state == XknxConnectionState.CONNECTED

    async def _zombie_watchdog_loop(self) -> None:
        """Detect a 'zombie' tunnel and force a full reconnect.

        xknx can report CONNECTED for hours while every outgoing telegram
        fails its L_DATA_CON confirmation — the IP1/bus stops acking without
        xknx's own heartbeat ever detecting a real disconnect (confirmed on
        the reporter's 2026-07-10 log: ~20 confirmation timeouts/min for 9h, with
        the periodic REST-session flush from #180 active throughout and not
        stopping it, since that fix only cycles REST auth, never the xknx
        tunnel object).

        Polls xknx's own cemi_count_outgoing_error counter — incremented on
        every ConfirmationError — instead of parsing xknx.log warning text.
        """
        try:
            while True:
                await asyncio.sleep(ZOMBIE_CHECK_INTERVAL)
                try:
                    if not self._xknx or self.simulation_mode:
                        continue
                    error_count = self._xknx.connection_manager.cemi_count_outgoing_error
                    incoming_count = self._xknx.connection_manager.cemi_count_incoming
                    delta = error_count - self._last_cemi_error_count
                    incoming_delta = incoming_count - self._last_cemi_incoming_count
                    self._record_confirmation_error_delta(max(delta, 0))
                    self._last_cemi_error_count = error_count
                    self._last_cemi_incoming_count = incoming_count
                    if delta < ZOMBIE_ERROR_THRESHOLD:
                        continue
                    now = time.monotonic()
                    if now - self._last_zombie_reconnect_at < ZOMBIE_RECONNECT_COOLDOWN:
                        continue
                    self._last_zombie_reconnect_at = now
                    last_rx = (
                        f"{now - self._last_telegram_received_at:.0f}s ago"
                        if self._last_telegram_received_at
                        else "never"
                    )
                    try:
                        backlog = self._xknx.telegram_queue.outgoing_queue.qsize()
                    except Exception:  # pragma: no cover - defensive
                        backlog = "?"
                    self._last_zombie_snapshot = self._capture_traffic_snapshot(
                        event="zombie_tunnel",
                        backlog=backlog,
                        confirmation_failures=delta,
                        incoming_cemi_frames=incoming_delta,
                        last_incoming_telegram=last_rx,
                    )
                    _LOGGER.warning(
                        "KNX gateway %s:%s zombie tunnel detected — %d confirmation "
                        "failures in %ds with no disconnect event "
                        "(%s incoming CEMI frames in same window, last incoming "
                        "telegram: %s, %s telegrams queued outgoing), "
                        "forcing full reconnect",
                        self.host,
                        self.port,
                        delta,
                        ZOMBIE_CHECK_INTERVAL,
                        incoming_delta,
                        last_rx,
                        backlog,
                    )
                    self._zombie_recover_task = self.hass.async_create_task(
                        self._async_zombie_recover()
                    )
                except Exception as err:
                    _LOGGER.error(
                        "Zombie watchdog check failed (will retry in %ds): %s",
                        ZOMBIE_CHECK_INTERVAL,
                        err,
                    )
        except asyncio.CancelledError:
            _LOGGER.debug("Zombie watchdog loop cancelled")
            raise

    async def _async_zombie_recover(self) -> None:
        """Force a full REST+KNX reconnect after zombie-tunnel detection.

        Fire-and-forget task (scheduled via hass.async_create_task): never
        let the exception escape unhandled, matching _async_forced_refresh.
        Acquires _session_lock around the full disconnect+setup cycle so it
        can't race the periodic session-refresh loop or the reconnect
        handler over the REST session.

        Bounded by ZOMBIE_RECOVERY_TIMEOUT: a real zombie tunnel means the
        IP1 stops acking at the protocol level, and xknx.stop()/start() have
        no internal timeout for that — without this guard a stuck recovery
        holds _session_lock forever, starving every later recovery attempt
        AND the periodic proactive refresh (confirmed on the reporter's
        2026-07-17 log: 3h40 of repeated zombie detections with zero
        completion/failure logged, because the very first recovery attempt
        never returned).
        """

        async def _recover() -> bool:
            # Snapshot IP1 slot state while the zombie condition is live —
            # after teardown the evidence is gone. Outside the lock: the
            # query is read-only and its 30s REST timeout must not extend
            # the lock hold.
            await self._log_slot_status("zombie detection")
            async with self._session_lock:
                await self.async_disconnect()
                return await self.async_setup()

        try:
            success = await asyncio.wait_for(_recover(), timeout=ZOMBIE_RECOVERY_TIMEOUT)
            if success:
                self._record_event(self._zombie_recovery_timestamps)
                self._arm_recovery_read_protection("zombie_recovery")
                _LOGGER.warning("Zombie-tunnel recovery complete (host=%s)", self.host)
            else:
                _LOGGER.error(
                    "Zombie-tunnel recovery failed to reconnect (host=%s) — " "retrying every %ds",
                    self.host,
                    ZOMBIE_RECOVERY_RETRY_INTERVAL,
                )
                self._schedule_recovery_retry()
        except asyncio.TimeoutError:
            self._connected = False
            _LOGGER.error(
                "Zombie-tunnel recovery timed out after %ss (host=%s) — "
                "_session_lock released, will retry at next zombie detection",
                ZOMBIE_RECOVERY_TIMEOUT,
                self.host,
            )
        except Exception as err:
            _LOGGER.error("Zombie-tunnel recovery failed (host=%s): %s", self.host, err)

    def _schedule_recovery_retry(self) -> None:
        """Start the retry loop unless one is already running."""
        if self._recovery_retry_task and not self._recovery_retry_task.done():
            return
        self._recovery_retry_task = self.hass.async_create_task(
            self._recovery_retry_loop(), name="luxor_recovery_retry"
        )

    async def _recovery_retry_loop(self) -> None:
        """Keep retrying async_setup() after a failed zombie recovery.

        Without this, one failed reconnect permanently kills self-healing:
        the watchdog and session-refresh loops are only (re)started inside a
        successful async_setup(), and async_disconnect() already cancelled
        the old watchdog before the failed attempt — so nothing is left to
        ever retry (confirmed on the reporter's 2026-08-10/08-12 logs: zero further
        zombie/refresh log lines after one failed recovery, "Cannot read -
        not connected" every minute until a physical bus restart).
        """
        attempt = 0
        try:
            while True:
                await asyncio.sleep(ZOMBIE_RECOVERY_RETRY_INTERVAL)
                if self._connected:
                    return  # something else already reconnected us
                async with self._session_lock:
                    if self._connected:
                        return
                    attempt += 1
                    try:
                        if await self.async_setup():
                            _LOGGER.warning(
                                "Reconnected to KNX Gateway %s:%s after zombie-recovery "
                                "retry (attempt %d)",
                                self.host,
                                self.port,
                                attempt,
                            )
                            return
                        _LOGGER.error(
                            "Zombie-recovery retry attempt %d failed (host=%s), "
                            "will retry in %ds",
                            attempt,
                            self.host,
                            ZOMBIE_RECOVERY_RETRY_INTERVAL,
                        )
                    except Exception as err:
                        _LOGGER.error(
                            "Zombie-recovery retry attempt %d failed (host=%s), "
                            "will retry in %ds: %s",
                            attempt,
                            self.host,
                            ZOMBIE_RECOVERY_RETRY_INTERVAL,
                            err,
                        )
        except asyncio.CancelledError:
            _LOGGER.debug("Zombie-recovery retry loop cancelled")
            raise

    def _on_connection_state_changed(self, state: XknxConnectionState) -> None:
        """Handle xknx connection state changes.

        Called synchronously by xknx on every state transition. Schedules async
        work via hass.async_create_task so the event loop is not blocked.
        """
        if not self._setup_complete:
            return  # Ignore events that fire before/during initial setup

        if state == XknxConnectionState.DISCONNECTED:
            self._connected = False
            self._record_event(self._disconnect_timestamps)
            self._last_disconnect_snapshot = self._capture_traffic_snapshot(
                event="disconnect",
                reconnect_failures_in_window=len(self._reconnect_failures),
            )
            _LOGGER.warning(
                "KNX gateway %s:%s disconnected — entities will be unavailable",
                self.host,
                self.port,
            )
            now = time.monotonic()
            self._reconnect_failures = [
                t for t in self._reconnect_failures if now - t < RECONNECT_FAILURE_WINDOW
            ]
            self._reconnect_failures.append(now)
            if len(self._reconnect_failures) >= RECONNECT_FAILURE_THRESHOLD:
                self._reconnect_failures.clear()
                _LOGGER.warning(
                    "KNX gateway %s:%s failed to reconnect %d times in %ds — forcing REST refresh",
                    self.host,
                    self.port,
                    RECONNECT_FAILURE_THRESHOLD,
                    RECONNECT_FAILURE_WINDOW,
                )
                self.hass.async_create_task(self._async_forced_refresh())
        elif state == XknxConnectionState.CONNECTING:
            _LOGGER.info("KNX gateway %s:%s reconnecting…", self.host, self.port)
        elif state == XknxConnectionState.CONNECTED:
            self._reconnect_failures.clear()
            _LOGGER.info(
                "KNX gateway %s:%s reconnected — re-enabling REST tunneling",
                self.host,
                self.port,
            )
            self.hass.async_create_task(self._async_on_reconnect())

    async def _async_on_reconnect(self) -> None:
        """Re-authenticate and re-enable tunneling after xknx auto-reconnect.

        xknx restores the KNX/IP transport layer on its own (auto_reconnect=True),
        but the IP1's REST tunneling authorisation must be explicitly renewed.
        Without this the gateway accepts the KNX connection but ignores all telegrams.

        Skips execution if _session_refresh_loop already holds the lock — that loop
        is already cycling the session and will set _connected=True on completion,
        so a concurrent logout here would create a duplicate orphaned session.
        """
        if not self._rest_client or self.simulation_mode:
            return
        age = time.monotonic() - self._last_refresh_at
        if age < RECONNECT_COOLDOWN_SECS:
            # Issue #247: a refresh-induced second DISCONNECTED clears _connected
            # after the refresh already set it True. The REST session is fresh, so
            # re-auth is skipped, but the flag must come back — otherwise nothing
            # restores it and every entity stays unavailable. Only restore if xknx
            # still reports CONNECTED: this task runs after the CONNECTED callback,
            # and a newer DISCONNECTED would schedule its own reconnect later.
            self._connected = self._xknx_is_connected()
            _LOGGER.info(
                "Recent REST refresh (%.0fs ago) — skipping reconnect re-auth (host=%s)",
                age,
                self.host,
            )
            return
        if self._session_lock.locked():
            _LOGGER.info(
                "Session refresh in progress — skipping reconnect re-auth (host=%s)", self.host
            )
            return
        async with self._session_lock:
            try:
                _LOGGER.info("Re-authenticating after reconnect (host=%s)", self.host)
                await self._rest_client.logout()
                await self._rest_client.login(self.username, self.password)
                await self._rest_client.enable_tunneling()
                # A DISCONNECTED may have arrived while awaiting REST: the next
                # CONNECTED schedules its own re-auth, so don't claim connected now.
                self._connected = self._xknx_is_connected()
                self._last_refresh_at = time.monotonic()
                self._arm_recovery_read_protection("reconnect")
                _LOGGER.info("Tunneling re-enabled — entities are available again")
            except Exception as err:
                _LOGGER.error(
                    "Failed to re-enable tunneling after reconnect: %s — "
                    "reload the integration if the gateway remains unreachable",
                    err,
                )

    async def async_send_telegram(
        self,
        group_address: str,
        value: bool | int | float | bytes,
        value_type: str = "binary",
        context: str = "user_command",
    ) -> bool:
        """Send a KNX telegram to a group address.

        Args:
            group_address: KNX group address (e.g., "1/2/3")
            value: Value to send
            value_type: Type of value ("binary", "percent", "temperature", etc.)

        Returns:
            True if successful, False otherwise
        """
        if self.simulation_mode:
            _LOGGER.warning(
                "🔥 SIMULATION: Would send %s=%s to KNX address %s",
                value_type,
                value,
                group_address,
            )
            return True

        if not self._connected or not self._xknx:
            _LOGGER.error("Cannot send telegram - not connected to KNX gateway")
            return False

        try:
            # Convert group address
            ga = GroupAddress(group_address)

            # Create payload based on value type
            if value_type == "binary":
                payload = GroupValueWrite(DPTBinary(int(value)))
            elif value_type == "percent":
                # DPT 5.001 (0-100%) - must be list!
                # Ensure value is numeric for division
                num_value = float(value) if not isinstance(value, (int, float)) else value
                byte_value = int(num_value * 255 / 100)
                payload = GroupValueWrite(DPTArray([byte_value]))
            elif value_type == "temperature":
                # DPT 9.001 (2-byte float for temperature in °C)
                encoded = DPT2ByteFloat().to_knx(float(value))
                payload = GroupValueWrite(encoded)
            else:
                # For now, treat unknown types as raw bytes
                payload = GroupValueWrite(
                    DPTArray(value if isinstance(value, (list, bytes)) else [int(value)])
                )

            # Create and send telegram
            telegram = Telegram(
                destination_address=ga,
                payload=payload,
            )

            await self._xknx.telegrams.put(telegram)
            self._record_traffic_event("write", context)
            self._writes_sent_total += 1

            _LOGGER.debug(
                "✅ Sent KNX telegram: %s=%s to %s",
                value_type,
                value,
                group_address,
            )
            return True

        except Exception as err:
            _LOGGER.error(
                "Failed to send telegram to %s: %s",
                group_address,
                err,
                exc_info=True,
            )
            return False

    async def async_read_group_address(
        self, group_address: str, is_initial: bool = False, context: str | None = None
    ) -> bool:
        """Send a read request to a KNX group address.

        Args:
            group_address: KNX group address to read
            is_initial: Whether this is an initial read after startup

        Returns:
            True if request was sent successfully
        """
        if self._no_read_addresses and str(GroupAddress(group_address)) in self._no_read_addresses:
            _LOGGER.debug(
                "Not reading %s: shared command address, a read can trigger actuators",
                group_address,
            )
            return False

        if self.simulation_mode:
            _LOGGER.debug(
                "🔥 SIMULATION: Would read from KNX address %s",
                group_address,
            )
            return True

        try:
            read_context = context or ("initial_startup" if is_initial else "state_refresh")
            initial_reserved = False
            while True:
                wait = 0.0
                async with self._read_lock:
                    if not self._connected or not self._xknx:
                        if initial_reserved:
                            self._initial_read_pending.discard(group_address)
                        self._reads_skipped_not_connected_total += 1
                        now = time.monotonic()
                        if now - self._last_not_connected_log_at >= NOT_CONNECTED_LOG_INTERVAL:
                            _LOGGER.error("Cannot read - not connected to KNX gateway")
                            self._last_not_connected_log_at = now
                        else:
                            _LOGGER.debug("Cannot read - not connected to KNX gateway")
                        return False

                    self._update_adaptive_read_state()
                    now = time.monotonic()
                    self._update_traffic_mode(now)

                    if now < self._read_degraded_until:
                        if initial_reserved:
                            self._initial_read_pending.discard(group_address)
                        self._reads_skipped_degraded_total += 1
                        if now - self._last_not_connected_log_at >= NOT_CONNECTED_LOG_INTERVAL:
                            _LOGGER.warning(
                                "Skipping read of %s — tunnel instability detected "
                                "(recent confirmation timeouts, cooldown %ss remaining)",
                                group_address,
                                int(self._read_degraded_until - now),
                            )
                            self._last_not_connected_log_at = now
                        return False

                    if now < self._read_quiet_until and read_context != "recovery_probe":
                        if initial_reserved:
                            self._initial_read_pending.discard(group_address)
                        self._reads_skipped_quiet_phase_total += 1
                        if now - self._last_not_connected_log_at >= NOT_CONNECTED_LOG_INTERVAL:
                            _LOGGER.warning(
                                "Skipping read of %s — recovery quiet phase active (%ss remaining)",
                                group_address,
                                int(self._read_quiet_until - now),
                            )
                            self._last_not_connected_log_at = now
                        return False

                    if (
                        is_initial
                        and group_address in self._initial_read_pending
                        and not initial_reserved
                    ):
                        self._initial_reads_deduplicated_total += 1
                        _LOGGER.debug(
                            "Initial read for %s already pending — skipping duplicate",
                            group_address,
                        )
                        return False

                    if is_initial and not initial_reserved:
                        self._initial_read_pending.add(group_address)
                        self._initial_reads_started_total += 1
                        initial_reserved = True

                    wait = self._get_read_interval(is_initial) - (now - self._last_read_sent_at)
                    if wait <= 0:
                        backlog = self._get_outgoing_backlog()
                        if (
                            isinstance(backlog, int)
                            and backlog >= OUTGOING_QUEUE_BACKPRESSURE_LIMIT
                        ):
                            if initial_reserved:
                                self._initial_read_pending.discard(group_address)
                            self._reads_skipped_backpressure_total += 1
                            now = time.monotonic()
                            if now - self._last_not_connected_log_at >= NOT_CONNECTED_LOG_INTERVAL:
                                _LOGGER.warning(
                                    "Skipping read of %s — %d telegrams already queued outgoing "
                                    "(gateway not keeping up)",
                                    group_address,
                                    backlog,
                                )
                                self._last_not_connected_log_at = now
                            return False

                        ga = GroupAddress(group_address)
                        telegram = Telegram(
                            destination_address=ga,
                            payload=GroupValueRead(),
                        )

                        await self._xknx.telegrams.put(telegram)
                        self._last_read_sent_at = time.monotonic()
                        self._record_traffic_event("read", read_context)
                        self._reads_sent_total += 1
                        _LOGGER.info(
                            "📤 Sent GroupValueRead to %s%s",
                            group_address,
                            " (INITIAL READ)" if is_initial else "",
                        )
                        return True

                await asyncio.sleep(wait)

        except Exception as err:
            _LOGGER.error("Failed to read from %s: %s", group_address, err)
            if is_initial and group_address in self._initial_read_pending:
                self._initial_read_pending.discard(group_address)
            return False

    def register_listener(
        self,
        group_address: str | int,
        callback: Callable[[str, Any], None],
    ) -> None:
        """Register a callback for incoming telegrams to a specific group address.

        Args:
            group_address: KNX group address to listen to (int or "x/y/z")
            callback: Callback function that receives (group_address, value)
        """
        # Normalize key to consistent string form "x/y/z"
        try:
            normalized = str(GroupAddress(group_address))
        except Exception as err:
            _LOGGER.debug("Could not parse group address %r, using as-is: %s", group_address, err)
            normalized = str(group_address)

        if normalized not in self._listeners:
            self._listeners[normalized] = []

        self._listeners[normalized].append(callback)
        _LOGGER.debug(
            "Registered listener for KNX address %s",
            normalized,
        )

    def set_group_address_labels(self, label_map: dict[str, list[str]]) -> None:
        """Provide a GA→labels map to enrich KNX logs with names.

        Args:
            label_map: Mapping of 'x/y/z' → ['Name (ID)', ...]
        """
        self._ga_label_map = label_map or {}
        _LOGGER.debug("Loaded %d GA labels for log enrichment", len(self._ga_label_map))

    def set_individual_address_labels(self, label_map: dict[str, list[str]]) -> None:
        """Provide an IA→labels map to enrich KNX logs with source device names."""
        self._ia_label_map = label_map or {}
        _LOGGER.debug("Loaded %d IA labels for log enrichment", len(self._ia_label_map))

    def unregister_listener(
        self,
        group_address: str | int,
        callback: Callable[[str, Any], None],
    ) -> None:
        """Unregister a callback for a group address."""
        try:
            normalized = str(GroupAddress(group_address))
        except Exception as err:
            _LOGGER.debug("Could not parse group address %r, using as-is: %s", group_address, err)
            normalized = str(group_address)

        if normalized in self._listeners:
            try:
                self._listeners[normalized].remove(callback)
                _LOGGER.debug("Unregistered listener for %s", normalized)
            except ValueError:
                pass

    async def _telegram_received_callback(self, telegram: Telegram) -> None:
        """Handle incoming KNX telegrams."""
        # Track bus liveness BEFORE the payload filter — a GroupValueRead from
        # another client still proves the bus alive (zombie-detection diagnostic).
        self._last_telegram_received_at = time.monotonic()

        if not isinstance(telegram.payload, (GroupValueWrite, GroupValueResponse)):
            return

        try:
            # Get group address as string
            group_address = str(telegram.destination_address)
            source_address = str(telegram.source_address) if telegram.source_address else "unknown"

            # Extract value from payload
            payload_value = telegram.payload.value

            if payload_value is None:
                _LOGGER.debug("Received telegram with None value for %s", group_address)
                return

            # Handle different DPT types
            value: bool | int | float | bytes | tuple | list
            if isinstance(payload_value, DPTBinary):
                value = payload_value.value
            elif isinstance(payload_value, DPTArray):
                # Decode DPT arrays based on length
                raw_value = payload_value.value
                if isinstance(raw_value, (list, tuple, bytes)) and len(raw_value) == 1:
                    # DPT 5.001 (percent): 0-255 → 0-100
                    byte_val = int(raw_value[0])
                    value = int(byte_val * 100 / 255)
                elif isinstance(raw_value, (list, tuple, bytes)) and len(raw_value) == 2:
                    # 2-byte float (DPT 9.xxx), used by Wetterstation (Temp, Wind, Lux)
                    try:
                        # IMPORTANT: from_knx() expects DPTArray object, not bytes!
                        value = DPT2ByteFloat().from_knx(payload_value)
                    except Exception as err:
                        _LOGGER.debug("DPT2ByteFloat decode failed for %r: %s", payload_value, err)
                        value = raw_value
                else:
                    # Unknown DPT - return raw value
                    value = raw_value
            elif isinstance(payload_value, (list, tuple)) and len(payload_value) == 2:
                # Some telegrams surface the raw tuple directly, handle as 2-byte float
                try:
                    # Create DPTArray from raw tuple for conversion
                    value = DPT2ByteFloat().from_knx(DPTArray(payload_value))
                except Exception as err:
                    _LOGGER.debug("DPT2ByteFloat decode failed for %r: %s", payload_value, err)
                    value = payload_value
            elif isinstance(payload_value, int):
                # Direct integer value (common for binary/switch)
                value = bool(payload_value)
            else:
                value = payload_value

            # Track initial read completion
            was_initial = group_address in self._initial_read_pending
            if was_initial:
                self._initial_read_pending.discard(group_address)

            telegram_type = (
                "Response" if isinstance(telegram.payload, GroupValueResponse) else "Write"
            )

            # Determine sensor type emoji and label for DPT 9.xxx floats
            sensor_emoji = ""
            sensor_label = ""
            if isinstance(value, float):
                # Try to get known sensor type from entity mapping first
                detected_type = self._ga_sensor_type_map.get(group_address)
                if not detected_type:
                    # Fallback to value-based heuristic for unknown addresses
                    detected_type = self._detect_sensor_type(value)

                type_info = {
                    "temperature": ("🌡️", "Temperature", "°C", 1),
                    "humidity": ("💧", "Humidity", "%", 1),
                    "illuminance": ("☀️", "Illuminance", "lx", 1),
                    "pressure": ("🌪️", "Pressure", "hPa", 100),  # Convert Pa to hPa
                    "wind_speed": ("🌬️", "Wind", "m/s", 1),
                    "generic_sensor": ("📊", "Sensor", "", 1),
                }
                emoji, label, unit, divisor = type_info.get(detected_type, ("📊", "Sensor", "", 1))
                sensor_emoji = emoji
                display_value = value / divisor
                sensor_label = (
                    f"{label}: {display_value:.1f}{unit}"
                    if unit
                    else f"{label}: {display_value:.1f}"
                )

            # Per-telegram logging is DEBUG only — on a busy bus this fires for
            # every telegram and floods INFO logs (HA's log rate-limiter trips).
            if isinstance(value, float):
                _LOGGER.debug(
                    "%s KNX %s %s → %s (%s)",
                    sensor_emoji,
                    sensor_label,
                    source_address,
                    group_address,
                    telegram_type,
                )
            else:
                _LOGGER.debug(
                    "KNX Telegram: %s → %s = %s (%s)",
                    source_address,
                    group_address,
                    value,
                    telegram_type,
                )
            # Enrich with labels if known
            labels = self._ga_label_map.get(group_address)
            labels_str = f" | {', '.join(labels)}" if labels else ""
            # Source device enrichment via individual address
            try:
                source_addr = str(telegram.source_address)
            except Exception as err:
                _LOGGER.debug("Could not stringify telegram source address: %s", err)
                source_addr = "?"
            src_labels = self._ia_label_map.get(source_addr)
            src_str = (
                f" ← from {source_addr} ({', '.join(src_labels)})"
                if src_labels
                else f" ← from {source_addr}"
            )
            _LOGGER.debug(
                "📥 Received KNX %s: %s=%s (DPT: %s)%s%s%s",
                telegram_type,
                group_address,
                value,
                type(payload_value).__name__,
                " ✅ INITIAL READ RESPONSE" if was_initial else "",
                labels_str,
                src_str,
            )

            # Notify listeners
            if group_address in self._listeners:
                # Create snapshot to avoid modification during iteration
                callbacks = list(self._listeners[group_address])
                _LOGGER.debug(
                    "🔔 Notifying %d listener(s) for address %s", len(callbacks), group_address
                )
                for callback in callbacks:
                    try:
                        # Ensure callbacks run in HA event loop thread to avoid thread-safety issues.
                        # In tests or simulation, hass may not provide a loop; fallback to direct call.
                        loop = getattr(self.hass, "loop", None)
                        call_in_loop = getattr(loop, "call_soon_threadsafe", None) if loop else None
                        if callable(call_in_loop):
                            call_in_loop(callback, group_address, value)
                        else:
                            callback(group_address, value)
                    except Exception as err:
                        _LOGGER.error(
                            "Error scheduling listener callback for %s: %s",
                            group_address,
                            err,
                        )

                # Auto-discovery: Track DPT 9.xxx values in sensor range (exclude known LXP addresses)
                if (
                    isinstance(value, float)
                    and group_address not in self._discovered_sensors
                    and group_address not in self._known_addresses
                ):
                    await self._process_discovery_candidate(group_address, value)

        except Exception as err:
            _LOGGER.error("Error processing incoming telegram: %s", err, exc_info=True)

    async def process_incoming_value(
        self,
        group_address: str,
        value: bool | int | float | bytes | tuple | list,
        value_type: str | None = None,
    ) -> None:
        """Process an externally pushed value (e.g., from webhook or websocket push).

        This normalizes the incoming value similarly to telegram payload processing and
        notifies registered listeners as if a telegram was received. It's used by the
        webhook/WebSocket push spike to integrate external push events into the system.
        """
        try:
            # Normalize address the same way register_listener does, so callers
            # (e.g. climate.py's own-write fan-out) can pass either an int or a
            # "x/y/z" string and still match the registered listener key.
            try:
                group_address = str(GroupAddress(group_address))
            except Exception as err:
                _LOGGER.debug(
                    "Could not parse group address %r, using as-is: %s", group_address, err
                )

            # Normalize value similar to _telegram_received_callback
            processed_value = value

            # If explicit type provided, coerce accordingly
            if value_type == "binary" or isinstance(value, bool):
                processed_value = bool(value)
            elif value_type == "percent":
                # Coerce to int percentage robustly; handle unexpected value types
                if isinstance(value, (int, float, str)):
                    try:
                        processed_value = int(float(value))
                    except (TypeError, ValueError):
                        processed_value = 0
                else:
                    processed_value = 0
            elif isinstance(value, (list, tuple, bytes)) and len(value) == 2:
                # Attempt to decode 2-byte float
                try:
                    processed_value = DPT2ByteFloat().from_knx(DPTArray(value))
                except Exception as err:
                    _LOGGER.debug("DPT2ByteFloat decode failed for %r: %s", value, err)
                    processed_value = value
            elif isinstance(value, int):
                # Preserve integer semantics (e.g., 0/1 for binary)
                processed_value = bool(value) if value in (0, 1) else value
            # else leave as-is (float, DPTArray-like, etc.)

            # Log incoming push
            _LOGGER.debug("📥 External push: %s = %s", group_address, processed_value)

            # Notify listeners if any
            if group_address in self._listeners:
                callbacks = list(self._listeners[group_address])
                for callback in callbacks:
                    try:
                        loop = getattr(self.hass, "loop", None)
                        call_in_loop = getattr(loop, "call_soon_threadsafe", None) if loop else None
                        if callable(call_in_loop):
                            call_in_loop(callback, group_address, processed_value)
                        else:
                            callback(group_address, processed_value)
                    except Exception as err:
                        _LOGGER.error(
                            "Error scheduling listener callback for pushed value %s: %s",
                            group_address,
                            err,
                        )

            # Run discovery logic for float values
            if isinstance(processed_value, float) and group_address not in self._known_addresses:
                await self._process_discovery_candidate(group_address, processed_value)

        except Exception as err:
            _LOGGER.error("Error processing incoming pushed value: %s", err, exc_info=True)

    @property
    def connected(self) -> bool:
        """Return connection status."""
        return self._connected

    @property
    def xknx(self) -> XKNX | None:
        """Return XKNX instance for advanced usage."""
        return self._xknx

    @staticmethod
    def _prune_event_window(events: deque[float], window_seconds: int | float, now: float) -> None:
        """Drop timestamps older than the requested rolling window."""
        cutoff = now - window_seconds
        while events and events[0] < cutoff:
            events.popleft()

    def _record_event(self, events: deque[float], now: float | None = None) -> None:
        """Record a timestamped event."""
        events.append(time.monotonic() if now is None else now)

    def _record_traffic_event(self, direction: str, reason: str) -> None:
        """Record a read/write event including its category and peak tracking."""
        now = time.monotonic()
        if direction == "read":
            self._record_event(self._read_timestamps, now)
            self._read_reason_timestamps[reason].append(now)
            self._read_reason_totals[reason] += 1
            self._prune_event_window(self._read_timestamps, 60, now)
            self._prune_event_window(self._read_reason_timestamps[reason], 60, now)
            self._max_reads_per_10_seconds = max(
                self._max_reads_per_10_seconds,
                self._count_events_since(self._read_timestamps, now - 10),
            )
            return

        self._record_event(self._write_timestamps, now)
        self._write_reason_timestamps[reason].append(now)
        self._write_reason_totals[reason] += 1
        self._prune_event_window(self._write_timestamps, 60, now)
        self._prune_event_window(self._write_reason_timestamps[reason], 60, now)
        self._max_writes_per_10_seconds = max(
            self._max_writes_per_10_seconds,
            self._count_events_since(self._write_timestamps, now - 10),
        )

    def _get_outgoing_backlog(self) -> int:
        """Return current outgoing backlog and track the running maximum."""
        try:
            backlog = self._xknx.telegram_queue.outgoing_queue.qsize() if self._xknx else 0
        except Exception:  # pragma: no cover - defensive, queue may be mocked
            backlog = 0
        if not isinstance(backlog, int):
            backlog = 0
        self._max_outgoing_backlog = max(self._max_outgoing_backlog, backlog)
        return backlog

    def _record_confirmation_error_delta(self, delta: int) -> None:
        """Track recent confirmation failures for adaptive read suppression."""
        if delta <= 0:
            return
        now = time.monotonic()
        self._prune_event_window(self._recent_confirmation_errors, READ_DEGRADE_WINDOW, now)
        for _ in range(delta):
            self._recent_confirmation_errors.append(now)
        if len(self._recent_confirmation_errors) >= READ_DEGRADE_ERROR_THRESHOLD:
            self._read_degraded_until = max(self._read_degraded_until, now + READ_DEGRADE_COOLDOWN)

    def _update_adaptive_read_state(self) -> None:
        """Refresh rolling confirmation-timeout state from xknx counters."""
        now = time.monotonic()
        self._prune_event_window(self._recent_confirmation_errors, READ_DEGRADE_WINDOW, now)
        if not self._xknx or self.simulation_mode:
            return
        try:
            error_count = self._xknx.connection_manager.cemi_count_outgoing_error
        except Exception:  # pragma: no cover - defensive
            return
        if not isinstance(error_count, int):
            return
        delta = max(0, error_count - self._adaptive_cemi_error_count)
        self._adaptive_cemi_error_count = error_count
        self._record_confirmation_error_delta(delta)

    def _arm_recovery_read_protection(self, source: str) -> None:
        """Enter a gentler traffic phase after reconnect/recovery work."""
        now = time.monotonic()
        self._read_quiet_until = max(self._read_quiet_until, now + RECOVERY_READ_QUIET_PERIOD)
        self._cautious_reads_until = max(self._cautious_reads_until, now + CAUTIOUS_TRAFFIC_PERIOD)
        self._update_traffic_mode(now)
        _LOGGER.info(
            "Traffic mode %s armed after %s (quiet %ss, cautious %ss)",
            self._traffic_mode,
            source,
            RECOVERY_READ_QUIET_PERIOD,
            CAUTIOUS_TRAFFIC_PERIOD,
        )

    def _update_traffic_mode(self, now: float | None = None) -> None:
        """Update the externally visible traffic mode."""
        current = time.monotonic() if now is None else now
        self._prune_event_window(self._recent_confirmation_errors, READ_DEGRADE_WINDOW, current)
        if current < self._read_degraded_until:
            self._traffic_mode = "protected"
        elif current < self._read_quiet_until:
            self._traffic_mode = "recovery"
        elif current < self._cautious_reads_until or self._recent_confirmation_errors:
            self._traffic_mode = "cautious"
        else:
            self._traffic_mode = "normal"

    def _get_read_interval(self, is_initial: bool) -> float:
        """Return the current pacing interval for outgoing read requests."""
        interval = READ_REQUEST_INTERVAL
        if is_initial:
            interval = max(interval, INITIAL_READ_REQUEST_INTERVAL)
        if self._traffic_mode in {"cautious", "recovery"}:
            interval = max(interval, CAUTIOUS_READ_REQUEST_INTERVAL)
        return interval

    @staticmethod
    def _count_events_since(events: deque[float], cutoff: float) -> int:
        """Count events in the deque that occurred after cutoff."""
        return sum(1 for timestamp in events if timestamp >= cutoff)

    @staticmethod
    def _window_reason_counts(
        events: defaultdict[str, deque[float]], cutoff: float
    ) -> dict[str, int]:
        """Return counts per traffic reason for the last minute."""
        counts: dict[str, int] = {}
        for reason, timestamps in events.items():
            count = sum(1 for timestamp in timestamps if timestamp >= cutoff)
            if count:
                counts[reason] = count
        return counts

    def _capture_traffic_snapshot(self, event: str, **extra: Any) -> dict[str, Any]:
        """Capture a diagnostic traffic snapshot around a disconnect/zombie event."""
        now = time.monotonic()
        for timestamps in self._read_reason_timestamps.values():
            self._prune_event_window(timestamps, 60, now)
        for timestamps in self._write_reason_timestamps.values():
            self._prune_event_window(timestamps, 60, now)
        self._update_traffic_mode(now)
        snapshot = {
            "event": event,
            "traffic_mode": self._traffic_mode,
            "reads_last_minute": self._window_reason_counts(self._read_reason_timestamps, now - 60),
            "writes_last_minute": self._window_reason_counts(
                self._write_reason_timestamps, now - 60
            ),
            "current_outgoing_backlog": self._get_outgoing_backlog(),
            "pending_initial_reads": self.pending_initial_reads,
            "recent_confirmation_failures": len(self._recent_confirmation_errors),
            "recovery_quiet_seconds_remaining": max(0, int(self._read_quiet_until - now)),
        }
        snapshot.update(extra)
        return snapshot

    def get_traffic_stats(self) -> dict[str, Any]:
        """Return current traffic-mitigation telemetry for diagnostics."""
        now = time.monotonic()
        self._update_traffic_mode(now)
        self._prune_event_window(self._read_timestamps, 60, now)
        self._prune_event_window(self._write_timestamps, 60, now)
        self._prune_event_window(self._disconnect_timestamps, 3600, now)
        self._prune_event_window(self._zombie_recovery_timestamps, 3600, now)
        self._prune_event_window(self._recent_confirmation_errors, READ_DEGRADE_WINDOW, now)
        for timestamps in self._read_reason_timestamps.values():
            self._prune_event_window(timestamps, 60, now)
        for timestamps in self._write_reason_timestamps.values():
            self._prune_event_window(timestamps, 60, now)

        return {
            "reads_sent_total": self._reads_sent_total,
            "reads_last_minute": len(self._read_timestamps),
            "reads_by_reason_total": dict(self._read_reason_totals),
            "reads_last_minute_by_reason": self._window_reason_counts(
                self._read_reason_timestamps, now - 60
            ),
            "writes_sent_total": self._writes_sent_total,
            "writes_last_minute": len(self._write_timestamps),
            "writes_by_reason_total": dict(self._write_reason_totals),
            "writes_last_minute_by_reason": self._window_reason_counts(
                self._write_reason_timestamps, now - 60
            ),
            "reads_skipped_not_connected_total": self._reads_skipped_not_connected_total,
            "reads_skipped_backpressure_total": self._reads_skipped_backpressure_total,
            "reads_skipped_degraded_total": self._reads_skipped_degraded_total,
            "reads_skipped_quiet_phase_total": self._reads_skipped_quiet_phase_total,
            "initial_reads_started_total": self._initial_reads_started_total,
            "initial_reads_deduplicated_total": self._initial_reads_deduplicated_total,
            "pending_initial_reads": self.pending_initial_reads,
            "disconnects_last_hour": len(self._disconnect_timestamps),
            "zombie_recoveries_last_hour": len(self._zombie_recovery_timestamps),
            "recent_confirmation_failures": len(self._recent_confirmation_errors),
            "traffic_mode": self._traffic_mode,
            "read_degraded": now < self._read_degraded_until,
            "read_degraded_seconds_remaining": max(0, int(self._read_degraded_until - now)),
            "recovery_quiet_seconds_remaining": max(0, int(self._read_quiet_until - now)),
            "cautious_mode_seconds_remaining": max(0, int(self._cautious_reads_until - now)),
            "read_rate_limit_interval_seconds": self._get_read_interval(False),
            "initial_read_rate_limit_interval_seconds": self._get_read_interval(True),
            "max_reads_per_10_seconds": self._max_reads_per_10_seconds,
            "max_writes_per_10_seconds": self._max_writes_per_10_seconds,
            "current_outgoing_backlog": self._get_outgoing_backlog(),
            "max_outgoing_backlog": self._max_outgoing_backlog,
            "teardown_dropped_telegrams_total": self._teardown_dropped_telegrams_total,
            "last_disconnect_snapshot": self._last_disconnect_snapshot,
            "last_zombie_snapshot": self._last_zombie_snapshot,
        }

    async def async_batch_read_group_addresses(
        self, addresses: list[str], delay_ms: int = 50
    ) -> int:
        """Send batch read requests with small delay between each.

        Args:
            addresses: List of KNX group addresses to read
            delay_ms: Delay in milliseconds between reads (default: 50ms)

        Returns:
            Number of successfully sent read requests
        """
        import asyncio

        if not addresses:
            return 0

        _LOGGER.info("📖 Starting batch read of %d addresses", len(addresses))

        success_count = 0
        for i, address in enumerate(addresses):
            if await self.async_read_group_address(address, is_initial=True):
                success_count += 1

            # Small delay to avoid overwhelming the bus
            if i < len(addresses) - 1:  # Skip delay after last address
                await asyncio.sleep(delay_ms / 1000.0)

        _LOGGER.info(
            "📖 Batch read completed: %d/%d successful",
            success_count,
            len(addresses),
        )

        return success_count

    @property
    def pending_initial_reads(self) -> int:
        """Return number of pending initial reads."""
        return len(self._initial_read_pending)

    async def _process_discovery_candidate(self, group_address: str, value: float) -> None:
        """
        Process a potential auto-discovery candidate.

        Track DPT 9.xxx float values and create sensors after stable readings.

        Args:
            group_address: KNX group address (e.g., "5/1/10")
            value: Converted float value
        """
        # Skip if address is known from LXP
        if group_address in self._known_addresses:
            return

        # Skip if already discovered
        if group_address in self._discovered_sensors:
            return

        now = datetime.now()

        # Add to candidates
        self._discovery_candidates[group_address].append((value, now))

        # Keep only recent samples (last 10 minutes) AND limit max samples per address
        cutoff = now.timestamp() - 600
        self._discovery_candidates[group_address] = [
            (v, t) for v, t in self._discovery_candidates[group_address] if t.timestamp() > cutoff
        ][
            -DISCOVERY_MAX_CANDIDATES_PER_ADDRESS:
        ]  # Keep only last N samples (prevent memory leak)

        # Check if we have enough stable samples
        samples = self._discovery_candidates[group_address]
        if len(samples) < DISCOVERY_MIN_SAMPLES:
            return

        # Check value stability (last N samples within tolerance)
        recent_values = [v for v, _ in samples[-DISCOVERY_MIN_SAMPLES:]]
        avg_value = sum(recent_values) / len(recent_values)
        max_deviation = max(abs(v - avg_value) for v in recent_values)

        if max_deviation > DISCOVERY_VALUE_TOLERANCE:
            _LOGGER.debug(
                "Discovery candidate %s unstable: deviation=%.2f (samples=%s)",
                group_address,
                max_deviation,
                recent_values,
            )
            return

        # Stable sensor detected! Determine type based on value range
        sensor_type = self._detect_sensor_type(avg_value)

        sensor_info = {
            "address": group_address,
            "type": sensor_type,
            "last_value": value,
            "discovered_at": now.isoformat(),
            "sample_count": len(samples),
        }

        self._discovered_sensors[group_address] = sensor_info

        _LOGGER.info(
            "🔍 Auto-discovered sensor: %s (%s) = %.2f", group_address, sensor_type, avg_value
        )

        # Add to pending discoveries (debounced callback)
        self._pending_discoveries.append(sensor_info)

        # Trigger debounced callback
        await self._trigger_debounced_callbacks()

    def _detect_sensor_type(self, value: float) -> str:
        """
        Detect sensor type based on value range.

        DPT 9.xxx subtypes:
        - Temperature: -273..+670°C (typical: -50..+50°C)
        - Lux: 0..670760 lux (typical: 0..100000)
        - Humidity: 0..100% (exact)
        - Pressure: 0..14000 Pa (typical: 95000..110000 Pa)
        - Wind: 0..670 m/s
        """
        # Pressure: Usually in Pa range (95000-110000 Pa for atmospheric pressure)
        if 90000 <= value <= 120000:
            return "pressure"
        # Illuminance: Large positive values (>150)
        elif value > 150:
            return "illuminance"
        # Humidity: 0-100% range, typically with decimals
        elif 0 <= value <= 100 and value > 50:  # Over 50 more likely humidity than temperature
            return "humidity"
        # Temperature: -50 to +50°C typical range
        elif -50 <= value <= 50:
            return "temperature"
        # Fallback
        else:
            return "generic_sensor"

    def register_discovery_callback(self, callback: Callable[[dict], None]) -> None:
        """Register a callback for when new sensors are discovered."""
        self._discovery_callbacks.append(callback)

    def get_discovered_sensors(self) -> dict[str, dict[str, Any]]:
        """Return all discovered sensors."""
        return self._discovered_sensors.copy()

    def load_discovered_sensors(self, sensors: dict[str, dict[str, Any]]) -> None:
        """Load previously discovered sensors (e.g., from config entry)."""
        self._discovered_sensors = sensors.copy()
        _LOGGER.info("Loaded %d discovered sensors from storage", len(sensors))

    def set_known_addresses(self, addresses: set[str]) -> None:
        """Set known LXP addresses to exclude from auto-discovery."""
        self._known_addresses = addresses
        _LOGGER.info(
            "Registered %d known LXP addresses (excluded from auto-discovery)", len(addresses)
        )

    def set_no_read_addresses(self, addresses: set[str]) -> None:
        """Set group addresses that must never be read (see compute_no_read_addresses)."""
        self._no_read_addresses = set(addresses)
        _LOGGER.debug("Registered %d never-read command addresses", len(addresses))

    def set_sensor_types(self, sensor_types: dict[str, str]) -> None:
        """Set known sensor types for accurate logging (e.g., {'5/0/3': 'illuminance'})."""
        self._ga_sensor_type_map = sensor_types
        _LOGGER.debug("Registered %d sensor type mappings", len(sensor_types))

    async def _trigger_debounced_callbacks(self) -> None:
        """Trigger discovery callbacks with debouncing to prevent reload loops."""
        # Cancel existing debounce task
        if self._debounce_task and not self._debounce_task.done():
            self._debounce_task.cancel()

        # Schedule new debounced task
        self._debounce_task = asyncio.create_task(self._execute_debounced_callbacks())

    async def _execute_debounced_callbacks(self) -> None:
        """Execute callbacks after debounce delay."""
        try:
            await asyncio.sleep(self.discovery_timeout)

            # Process all pending discoveries in one batch
            if self._pending_discoveries:
                discoveries = self._pending_discoveries.copy()
                self._pending_discoveries.clear()

                _LOGGER.info(
                    "🚀 Triggering callbacks for %d discovered sensors (debounced)",
                    len(discoveries),
                )

                for sensor_info in discoveries:
                    for callback in self._discovery_callbacks:
                        try:
                            callback(sensor_info)
                        except Exception as err:
                            _LOGGER.error("Error in discovery callback: %s", err)
        except asyncio.CancelledError:
            _LOGGER.debug("Debounce task cancelled (new discoveries incoming)")
