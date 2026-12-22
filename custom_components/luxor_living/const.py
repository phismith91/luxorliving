"""Constants for the LUXORliving integration."""

from __future__ import annotations

DOMAIN = "luxor_living"

# Configuration
CONF_LXP_FILE = "lxp_file"
# Optional variant of CONF_LXP_FILE: the name of the project file as stored on
# the gateway. When present, the project is downloaded from
# GET /rest/project/<name> instead of reading CONF_LXP_FILE from disk.
CONF_LXP_PROJECT = "lxp_project"
CONF_SIMULATION_MODE = "simulation_mode"
CONF_CONNECTION_TYPE = "connection_type"
CONF_USERNAME = "username"
CONF_PASSWORD = "password"
CONF_SCAN_INTERVAL = "scan_interval"
CONF_LOG_LEVEL = "log_level"
CONF_DISCOVERY_TIMEOUT = "discovery_timeout"

# Defaults
DEFAULT_PORT = 3671  # KNX/IP default port
DEFAULT_HTTP_PORT = 443  # REST API HTTPS port (secure by default)
DEFAULT_CONNECTION_TYPE = "tunneling"
# Default credentials are used as UI form defaults only (common BAOS factory defaults)
# Actual credentials are entered by users and stored in encrypted config entry
DEFAULT_USERNAME = "admin"
DEFAULT_PASSWORD = "admin"
DEFAULT_SCAN_INTERVAL = 30  # seconds
SESSION_REFRESH_INTERVAL = 4 * 3600  # proactive REST session refresh every 4 h
PLANNED_REFRESH_GRACE = 20  # seconds entities stay available during the planned 4 h cycle
SESSION_REFRESH_RETRY_INTERVAL = 60  # first retry delay after a failed refresh (doubles)
SESSION_REFRESH_RETRY_MAX_INTERVAL = 300  # retry backoff cap
REFRESH_REPAIR_THRESHOLD = 3  # consecutive failed refreshes before a Repairs issue is shown
RECONNECT_FAILURE_THRESHOLD = 5  # forced REST refresh after this many DISCONNECTED events in window
RECONNECT_FAILURE_WINDOW = 60  # seconds window for counting consecutive disconnects
RECONNECT_COOLDOWN_SECS = 30  # skip reconnect re-auth if a refresh happened this recently
READ_REQUEST_INTERVAL = 0.15  # minimum spacing between KNX group-read requests
INITIAL_READ_REQUEST_INTERVAL = 0.35  # gentler pacing for startup state synchronisation
CAUTIOUS_READ_REQUEST_INTERVAL = 0.35  # slower reads while the gateway is in a fragile phase
READ_DEGRADE_ERROR_THRESHOLD = 3  # recent confirmation timeouts before non-essential reads pause
READ_DEGRADE_WINDOW = 60  # seconds window for recent confirmation-timeout tracking
READ_DEGRADE_COOLDOWN = 120  # seconds to suppress group reads after timeout surge
RECOVERY_READ_QUIET_PERIOD = 45  # seconds without non-essential reads after reconnect/recovery
CAUTIOUS_TRAFFIC_PERIOD = 300  # seconds of slower reads after a reconnect/recovery event
ZOMBIE_CHECK_INTERVAL = 30  # seconds between cemi_count_outgoing_error polls
ZOMBIE_ERROR_THRESHOLD = (
    5  # new L_DATA_CON confirmation failures per check interval to declare zombie tunnel
)
ZOMBIE_RECONNECT_COOLDOWN = (
    300  # seconds to wait after a zombie-triggered reconnect before arming again
)
ZOMBIE_RECOVERY_TIMEOUT = 120  # seconds before a stuck zombie-recovery (disconnect+setup) is abandoned, releasing _session_lock
ZOMBIE_RECOVERY_RETRY_INTERVAL = (
    60  # seconds between async_setup() retries after a failed zombie recovery
)
XKNX_INTERFACE_STOP_TIMEOUT = (
    5  # seconds for the forced knxip_interface.stop() after a stop() timeout
)
OUTGOING_QUEUE_BACKPRESSURE_LIMIT = (
    50  # skip entity-poll reads when this many telegrams are already queued outgoing
)
XKNX_STOP_TIMEOUT = 15  # seconds before a hanging xknx.stop() is abandoned during disconnect
NOT_CONNECTED_LOG_INTERVAL = 60  # rate-limit "not connected" ERROR log to once per N seconds
DEFAULT_LOG_LEVEL = "info"
DEFAULT_DISCOVERY_TIMEOUT = 2.0  # seconds

# Project bundled with the integration. Simulation mode has no gateway to fetch a
# project from and may have no real .lxp export to hand, so it falls back to
# this file. It uses the real LXP dialect and covers every supported platform,
# but describes invented devices and group addresses.
SAMPLE_PROJECT_FILENAME = "sample_project.lxp"

# KNX Connection Types
CONNECTION_TYPE_TUNNELING = "tunneling"
CONNECTION_TYPE_ROUTING = "routing"

# Push / Webhook options
CONF_PUSH_TOKEN = "push_token"
CONF_PUSH_WS_URL = "push_ws_url"
CONF_PUSH_WS_TOKEN = "push_ws_token"
# Push auth method: none | token | bearer | hmac
CONF_PUSH_AUTH_METHOD = "push_auth_method"

# Diagnostics consent option
CONF_ALLOW_DIAGNOSTICS = "allow_diagnostics"
DEFAULT_ALLOW_DIAGNOSTICS = False

# KNX Gateway
DATA_KNX_GATEWAY = "knx_gateway"
