"""Config flow for LUXORliving integration."""

from __future__ import annotations

import logging
import shutil
from contextlib import suppress
from pathlib import Path
from typing import TYPE_CHECKING, Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.components.file_upload import process_uploaded_file
from homeassistant.config_entries import ConfigFlowResult, OptionsFlow

if TYPE_CHECKING:
    from homeassistant.components.zeroconf import ZeroconfServiceInfo
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant, callback
from homeassistant.data_entry_flow import FlowResult, section
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.util.ssl import SSLCipherList

from .const import (
    CONF_ALLOW_DIAGNOSTICS,
    CONF_CONNECTION_TYPE,
    CONF_DISCOVERY_TIMEOUT,
    CONF_LOG_LEVEL,
    CONF_LXP_FILE,
    CONF_PASSWORD,
    CONF_PROJECT_SOURCE,
    CONF_SCAN_INTERVAL,
    CONF_SIMULATION_MODE,
    CONF_USERNAME,
    CONNECTION_TYPE_ROUTING,
    CONNECTION_TYPE_TUNNELING,
    DEFAULT_ALLOW_DIAGNOSTICS,
    DEFAULT_CONNECTION_TYPE,
    DEFAULT_DISCOVERY_TIMEOUT,
    DEFAULT_HTTP_PORT,
    DEFAULT_LOG_LEVEL,
    DEFAULT_PASSWORD,
    DEFAULT_PROJECT_SOURCE,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_USERNAME,
    DOMAIN,
    PROJECT_SOURCE_DOWNLOAD,
    PROJECT_SOURCE_UPLOAD,
)
from .lxp_parser import LXPParser
from .rest_client import (
    AuthenticationError,
    BAOSRestClient,
    ProjectFileError,
    ProjectFileUnsupportedError,
)

_LOGGER = logging.getLogger(__name__)

STORAGE_PATH = ".storage/luxor_living.{key}.lxp"
DOWNLOAD_STORAGE_PATH = ".storage/luxor_living.download.{name}"


def pick_project_file(names: list[str]) -> str | None:
    """Pick the LXP project file from a gateway file listing.

    Real installations carry several files: ``luxorProject.lxp``, backups
    (``*.lxu``), ``dpconfig.json``, ``luxorScenes.lxs`` and ``luxorUsers.lxc``.
    Only ``.lxp`` is the project, so match the extension case-insensitively and
    ignore everything else.

    Preference order:
    1. exactly ``luxorProject.lxp`` (what the IP1 web UI writes);
    2. otherwise the single ``.lxp`` in the listing;
    3. ``None`` when there is no ``.lxp``, or more than one and none is the
       canonical name (ambiguous: the caller asks the user to upload instead).
    """
    lxp_names = [n for n in names if n.lower().endswith(".lxp")]
    if not lxp_names:
        return None

    canonical = next((n for n in lxp_names if n.lower() == "luxorproject.lxp"), None)
    if canonical is not None:
        return canonical
    if len(lxp_names) == 1:
        return lxp_names[0]
    # Several candidates and no canonical name: refuse to guess.
    return None


def save_uploaded_lxp_file(hass: HomeAssistant, uploaded_file_id: str) -> str:
    """Save uploaded LXP file and return the storage path."""
    storage_path = hass.config.path(STORAGE_PATH.format(key=uploaded_file_id))

    with process_uploaded_file(hass, uploaded_file_id) as file_path:
        # Copy uploaded file to permanent storage
        shutil.copy(file_path, storage_path)

    _LOGGER.debug("Saved uploaded file to: %s", storage_path)
    return storage_path


# Screen 0: where does the project come from?
STEP_PROJECT_SOURCE_DATA_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_PROJECT_SOURCE, default=DEFAULT_PROJECT_SOURCE): selector.SelectSelector(
            selector.SelectSelectorConfig(
                options=[
                    selector.SelectOptionDict(
                        value=PROJECT_SOURCE_DOWNLOAD,
                        label="Download from the gateway (recommended)",
                    ),
                    selector.SelectOptionDict(
                        value=PROJECT_SOURCE_UPLOAD,
                        label="Upload an existing .lxp file",
                    ),
                ],
                mode=selector.SelectSelectorMode.LIST,
            )
        ),
    }
)

# Upload path: LXP file browser
STEP_LXP_DATA_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_LXP_FILE): selector.FileSelector(
            selector.FileSelectorConfig(accept=".lxp")
        ),
    }
)


class LuxorLivingConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for LUXORliving."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialize config flow."""
        self._lxp_file: str | None = None
        self._project_name: str | None = None
        self._discovered_host: str | None = None
        # Gateway IP read from the uploaded project file. When set, the gateway
        # form shows it as a locked field instead of asking for it again.
        self._lxp_gateway_host: str | None = None
        # Gateway supplied during the flow; set by async_step_download before
        # falling back to the upload step after a failed download.
        self._gateway: dict[str, Any] = {}

    async def async_step_zeroconf(self, discovery_info: ZeroconfServiceInfo) -> ConfigFlowResult:
        """Handle zeroconf discovery of a KNX/IP gateway."""
        host = discovery_info.host

        await self.async_set_unique_id(host)
        self._abort_if_unique_id_configured(updates={CONF_HOST: host})

        self._discovered_host = host
        self.context["title_placeholders"] = {"host": host}

        return await self.async_step_zeroconf_confirm()

    async def async_step_zeroconf_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask the user to confirm the discovered gateway and upload the LXP file."""
        if user_input is not None:
            return await self.async_step_user()

        return self.async_show_form(
            step_id="zeroconf_confirm",
            description_placeholders={"host": self._discovered_host or ""},
        )

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Screen 0: choose where the LXP project file comes from.

        The gateway can serve its own project file, so downloading it needs no
        LUXORPlug export. Uploading stays available for older firmware.
        """
        if user_input is not None:
            if user_input.get(CONF_PROJECT_SOURCE) == PROJECT_SOURCE_UPLOAD:
                return await self.async_step_upload()
            return await self.async_step_download()

        return self.async_show_form(
            step_id="user",
            data_schema=STEP_PROJECT_SOURCE_DATA_SCHEMA,
        )

    async def async_step_download(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Download path: collect credentials, download the project, create the entry."""
        errors: dict[str, str] = {}

        if user_input is not None:
            # Keep what was entered so a retry (bad credentials, download error)
            # shows the same values instead of resetting to the defaults.
            self._gateway = dict(user_input)
            connection_type = user_input.get(CONF_CONNECTION_TYPE, DEFAULT_CONNECTION_TYPE)
            try:
                await self._async_download_project(
                    host=user_input[CONF_HOST],
                    username=user_input.get(CONF_USERNAME, DEFAULT_USERNAME),
                    password=user_input.get(CONF_PASSWORD, DEFAULT_PASSWORD),
                    connection_type=connection_type,
                    simulation_mode=user_input.get(CONF_SIMULATION_MODE, False),
                )
            except (ConnectionError, TimeoutError) as err:
                _LOGGER.error("Connection error: %s", err)
                errors["base"] = "cannot_connect"
            except AuthenticationError:
                errors["base"] = "invalid_auth"
            except ProjectFileUnsupportedError:
                # No project endpoint (older firmware, or routing without the
                # REST API): fall back to the manual upload with the gateway
                # details already captured in self._gateway.
                return await self.async_step_upload()
            except ProjectFileError as err:
                _LOGGER.error("Could not download the project file: %s", err)
                errors["base"] = "download_failed"
            except ValueError as err:
                _LOGGER.error("Downloaded project file is not a valid LXP: %s", err)
                errors["base"] = "invalid_lxp"
            else:
                return await self._async_create_entry(user_input, connection_type=connection_type)

        return self.async_show_form(
            step_id="download",
            data_schema=self._gateway_schema(),
            errors=errors,
        )

    async def async_step_upload(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Upload path: pick an existing .lxp file, then configure the gateway."""
        errors: dict[str, str] = {}

        if user_input is not None:
            lxp_file_id = user_input[CONF_LXP_FILE]

            _LOGGER.debug("Received file input: %s (type: %s)", lxp_file_id, type(lxp_file_id))

            # Save uploaded file using Home Assistant's file_upload component
            try:
                lxp_file = await self.hass.async_add_executor_job(
                    save_uploaded_lxp_file, self.hass, lxp_file_id
                )

                _LOGGER.info("Resolved file path: %s", lxp_file)

            except (OSError, ValueError) as err:  # ValueError: unknown upload id
                _LOGGER.error("Failed to save uploaded file: %s", err)
                errors["base"] = "file_not_found"
                return self.async_show_form(
                    step_id="upload",
                    data_schema=STEP_LXP_DATA_SCHEMA,
                    errors=errors,
                )

            # Validate LXP file
            try:
                project_name = await self._validate_lxp_file(lxp_file)
                self._lxp_file = lxp_file
                self._project_name = project_name

                _LOGGER.info("LXP file selected: %s (Project: %s)", lxp_file, project_name)

                # Proceed to gateway configuration
                return await self.async_step_gateway()

            except OSError as err:
                _LOGGER.error("Cannot read file: %s", err)
                errors["base"] = "file_not_found"
            except ValueError as err:
                _LOGGER.error("Invalid LXP file: %s", err)
                errors["base"] = "invalid_lxp"

        return self.async_show_form(
            step_id="upload",
            data_schema=STEP_LXP_DATA_SCHEMA,
            errors=errors,
        )

    async def async_step_gateway(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle gateway configuration step."""
        errors: dict[str, str] = {}

        if user_input is not None:
            # Validate credentials if not in simulation mode
            if not user_input.get(CONF_SIMULATION_MODE, False):
                connection_type = user_input.get(CONF_CONNECTION_TYPE, DEFAULT_CONNECTION_TYPE)

                # For Tunneling: validate REST API credentials
                if connection_type == CONNECTION_TYPE_TUNNELING:
                    try:
                        await self._validate_credentials(
                            user_input[CONF_HOST],
                            user_input[CONF_USERNAME],
                            user_input[CONF_PASSWORD],
                        )
                    except (ConnectionError, TimeoutError) as err:
                        _LOGGER.error("Connection error: %s", err)
                        errors["base"] = "cannot_connect"
                        return self.async_show_form(
                            step_id="gateway",
                            data_schema=self._gateway_schema(),
                            errors=errors,
                            description_placeholders={
                                "project_name": self._project_name or "Unknown",
                            },
                        )
                    except AuthenticationError as err:
                        _LOGGER.error("Authentication failed: %s", err)
                        errors["base"] = "invalid_auth"
                        return self.async_show_form(
                            step_id="gateway",
                            data_schema=self._gateway_schema(),
                            errors=errors,
                            description_placeholders={
                                "project_name": self._project_name or "Unknown",
                            },
                        )
                else:
                    # For Routing: validate gateway is reachable (ping check).
                    # Run the blocking socket call in an executor and always close
                    # the probe socket to avoid leaking a file descriptor.
                    try:
                        import socket

                        def _probe() -> None:
                            sock = socket.create_connection(
                                (user_input[CONF_HOST], 3671), timeout=2
                            )
                            sock.close()

                        await self.hass.async_add_executor_job(_probe)
                    except (ConnectionRefusedError, TimeoutError, OSError) as err:
                        _LOGGER.error(
                            "Cannot reach KNX/IP gateway at %s:%s - %s",
                            user_input[CONF_HOST],
                            3671,
                            err,
                        )
                        errors["base"] = "cannot_connect"
                        return self.async_show_form(
                            step_id="gateway",
                            data_schema=self._gateway_schema(),
                            errors=errors,
                            description_placeholders={
                                "project_name": self._project_name or "Unknown",
                            },
                        )

            return await self._async_create_entry(
                user_input,
                connection_type=user_input.get(CONF_CONNECTION_TYPE, DEFAULT_CONNECTION_TYPE),
            )

        return self.async_show_form(
            step_id="gateway",
            data_schema=self._gateway_schema(),
            errors=errors,
            description_placeholders={
                "project_name": self._project_name or "Unknown",
            },
        )

    def _host_field(self) -> tuple[vol.Marker, Any]:
        """Host field for the gateway form.

        The uploaded project file names the gateway, so that address is shown
        read-only (a constant selector renders as a disabled field and submits
        the value as-is). Without it the field stays editable and pre-filled from
        zeroconf discovery or the gateway details captured during a download.
        """
        if self._lxp_gateway_host:
            # The default also covers clients that do not submit disabled fields.
            # The field label comes from the schema key ("host").
            return (
                vol.Required(CONF_HOST, default=self._lxp_gateway_host),
                selector.ConstantSelector(
                    selector.ConstantSelectorConfig(value=self._lxp_gateway_host)
                ),
            )

        default_host = self._gateway.get(CONF_HOST) or self._discovered_host or "192.168.1.3"
        return (
            vol.Required(CONF_HOST, default=default_host),
            selector.TextSelector(selector.TextSelectorConfig(type=selector.TextSelectorType.TEXT)),
        )

    def _gateway_schema(self) -> vol.Schema:
        """Gateway address, credentials and connection type.

        Pre-fills from zeroconf discovery, or from the gateway details already
        captured on the download screen when the flow fell back to an upload.
        The host is locked when the LXP file names the gateway.
        """
        gateway = self._gateway
        host_marker, host_selector = self._host_field()
        return vol.Schema(
            {
                host_marker: host_selector,
                vol.Required(
                    CONF_USERNAME, default=gateway.get(CONF_USERNAME, DEFAULT_USERNAME)
                ): str,
                vol.Required(
                    CONF_PASSWORD, default=gateway.get(CONF_PASSWORD, DEFAULT_PASSWORD)
                ): selector.TextSelector(
                    selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
                ),
                vol.Required(
                    CONF_CONNECTION_TYPE,
                    default=gateway.get(CONF_CONNECTION_TYPE, DEFAULT_CONNECTION_TYPE),
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=[
                            selector.SelectOptionDict(
                                value=CONNECTION_TYPE_TUNNELING,
                                label="Tunneling (BAOS REST API)",
                            ),
                            selector.SelectOptionDict(
                                value=CONNECTION_TYPE_ROUTING, label="Routing (KNX/IP)"
                            ),
                        ],
                        mode=selector.SelectSelectorMode.LIST,
                    )
                ),
                vol.Optional(
                    CONF_SIMULATION_MODE, default=gateway.get(CONF_SIMULATION_MODE, False)
                ): bool,
            }
        )

    async def _async_create_entry(
        self, gateway: dict[str, Any], *, connection_type: str
    ) -> ConfigFlowResult:
        """Create the config entry from the gateway input plus the project file."""
        # Prevent duplicate entries for the same gateway host
        await self.async_set_unique_id(gateway[CONF_HOST])
        self._abort_if_unique_id_configured()

        data = {
            CONF_LXP_FILE: self._lxp_file,
            CONF_HOST: gateway[CONF_HOST],
            CONF_USERNAME: gateway.get(CONF_USERNAME, DEFAULT_USERNAME),
            CONF_PASSWORD: gateway.get(CONF_PASSWORD, DEFAULT_PASSWORD),
            CONF_CONNECTION_TYPE: connection_type,
            CONF_SIMULATION_MODE: gateway.get(CONF_SIMULATION_MODE, False),
        }

        return self.async_create_entry(
            title=f"LUXORliving ({self._project_name})",
            data=data,
        )

    async def _async_download_project(
        self,
        *,
        host: str,
        username: str,
        password: str,
        connection_type: str,
        simulation_mode: bool = False,
    ) -> bytes:
        """Download the project file from the gateway and store it under .storage.

        The download happens here (not at setup) so a broken project file is
        reported while the user is still looking at the form. Writing it to disk
        keeps ``_async_setup_entry`` path-based.

        This is also the credential check: it logs in once and lists the files,
        so the caller must not validate the connection separately (that would
        cost a second LOGIN round-trip per submit).

        Returns the raw bytes; sets ``self._lxp_file`` and ``self._project_name``.

        Raises:
            ConnectionError/TimeoutError, AuthenticationError,
            ProjectFileUnsupportedError, ProjectFileError,
            ValueError (not valid LXP XML).
        """
        if connection_type == CONNECTION_TYPE_ROUTING:
            # No REST API on the routing path, so no download: fall back.
            raise ProjectFileUnsupportedError("Project download needs the REST API")

        if simulation_mode:
            # Simulation has no gateway to download from, so there is nothing to
            # fetch: fall back to the file picker without touching the network.
            raise ProjectFileUnsupportedError("Simulation mode has no gateway to download from")

        session = async_get_clientsession(
            self.hass, verify_ssl=False, ssl_cipher=SSLCipherList.INSECURE
        )
        async with BAOSRestClient(host, port=DEFAULT_HTTP_PORT, session=session) as client:
            await client.login(username, password)

            files = await client.list_project_files()
            filename = pick_project_file([f.get("name", "") for f in files])
            if filename is None:
                raise ProjectFileError(
                    "The gateway lists no .lxp project file; use a manual upload"
                )

            content = await client.fetch_project_file(filename)

        # Validate the download before it reaches the storage directory, then
        # write it once. The parser takes a path, so hand it a temporary file
        # and keep that file as the stored project (its name is deterministic).
        storage_path = self.hass.config.path(DOWNLOAD_STORAGE_PATH.format(name=Path(filename).name))
        await self.hass.async_add_executor_job(Path(storage_path).write_bytes, content)

        try:
            project = await LXPParser.parse_cached(storage_path)
        except (ValueError, OSError) as err:
            # Never leave an unparsable download behind.
            with suppress(OSError):
                await self.hass.async_add_executor_job(Path(storage_path).unlink)
            raise ValueError(str(err)) from err

        self._lxp_file = storage_path
        self._project_name = project.name
        # The user typed this host and it is reachable by definition, so it wins
        # over anything stored in the project file.
        self._lxp_gateway_host = None
        _LOGGER.info("Downloaded project file %s from %s", filename, host)
        return content

    async def async_step_reauth(self, entry_data: dict[str, Any]) -> ConfigFlowResult:
        """Handle reauthentication when credentials are rejected by the gateway."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Confirm reauthentication with new credentials."""
        errors: dict[str, str] = {}

        if user_input is not None:
            reauth_entry = self._get_reauth_entry()
            host = reauth_entry.data[CONF_HOST]
            try:
                await self._validate_credentials(
                    host, user_input[CONF_USERNAME], user_input[CONF_PASSWORD]
                )
            except (ConnectionError, TimeoutError):
                errors["base"] = "cannot_connect"
            except Exception:
                errors["base"] = "invalid_auth"
            else:
                return self.async_update_and_abort(
                    reauth_entry,
                    data_updates={
                        CONF_USERNAME: user_input[CONF_USERNAME],
                        CONF_PASSWORD: user_input[CONF_PASSWORD],
                    },
                )

        reauth_entry = self._get_reauth_entry()
        current_username = reauth_entry.data.get(CONF_USERNAME, DEFAULT_USERNAME)
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_USERNAME, default=current_username): str,
                    vol.Required(CONF_PASSWORD, default=DEFAULT_PASSWORD): selector.TextSelector(
                        selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
                    ),
                }
            ),
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Allow the user to update the LXP project file without re-entering gateway credentials."""
        errors: dict[str, str] = {}

        if user_input is not None:
            lxp_file_id = user_input[CONF_LXP_FILE]
            lxp_file = None
            try:
                lxp_file = await self.hass.async_add_executor_job(
                    save_uploaded_lxp_file, self.hass, lxp_file_id
                )
            except (OSError, ValueError):  # ValueError: unknown upload id
                errors["base"] = "file_not_found"

            if lxp_file:
                try:
                    project_name = await self._validate_lxp_file(lxp_file)
                except OSError:
                    errors["base"] = "file_not_found"
                except ValueError:
                    errors["base"] = "invalid_lxp"
                else:
                    return self.async_update_and_abort(
                        self._get_reconfigure_entry(),
                        data_updates={CONF_LXP_FILE: lxp_file},
                        title=f"LUXORliving ({project_name})",
                    )

        return self.async_show_form(
            step_id="reconfigure",
            data_schema=STEP_LXP_DATA_SCHEMA,
            errors=errors,
        )

    async def _validate_lxp_file(self, lxp_file: str) -> str:
        """Validate LXP file, remember its gateway and return the project name.

        Side effect: sets ``_lxp_gateway_host`` to the address stored in the
        project so the gateway form can show it instead of asking again. It is
        cleared when the file carries no real address.
        """
        file_path = Path(lxp_file).expanduser()

        if not file_path.exists():
            raise FileNotFoundError(f"LXP file not found: {lxp_file}")

        if not file_path.is_file():
            raise ValueError(f"Not a file: {lxp_file}")

        # Try to parse the file
        project = await LXPParser.parse_cached(str(file_path))

        # A host already entered on the download screen is reachable and wins
        # over the address recorded in the project (which may be stale).
        already_entered = bool(self._gateway.get(CONF_HOST))
        address_in_file = getattr(project, "gateway_address_from_file", False) is True
        self._lxp_gateway_host = (
            project.gateway_address if address_in_file and not already_entered else None
        )

        _LOGGER.debug(
            "Valid LXP file: %s (Project: %s, Gateway: %s)",
            lxp_file,
            project.name,
            self._lxp_gateway_host or "not in file",
        )
        return project.name

    async def _validate_credentials(self, host: str, username: str, password: str) -> None:
        """
        Validate credentials by attempting REST API login.

        Raises:
            AuthenticationError: If credentials are invalid
            Exception: If connection fails
        """
        _LOGGER.debug("🔐 Validating credentials for %s@%s", username, host)

        session = async_get_clientsession(
            self.hass, verify_ssl=False, ssl_cipher=SSLCipherList.INSECURE
        )
        async with BAOSRestClient(host, port=DEFAULT_HTTP_PORT, session=session) as client:
            # Attempt login - will raise AuthenticationError if invalid
            await client.login(username, password)
            _LOGGER.debug("Credentials validated successfully")

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> OptionsFlow:
        """Get the options flow for this handler."""
        return LuxorLivingOptionsFlow()


class LuxorLivingOptionsFlow(OptionsFlow):
    """Handle options flow for LUXORliving integration."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        """Manage the options."""
        if user_input is not None:
            # Flatten nested push_webhook section into a single dict before saving
            push_data = user_input.pop("push_webhook", {})
            flat_input = {**user_input, **push_data}

            if CONF_LOG_LEVEL in flat_input:
                await self._async_update_log_level(flat_input[CONF_LOG_LEVEL])

            return self.async_create_entry(title="", data=flat_input)  # type: ignore[return-value]

        # Get current values from config_entry (provided by OptionsFlow base class)
        current_simulation_mode = self.config_entry.options.get(
            CONF_SIMULATION_MODE,
            self.config_entry.data.get(CONF_SIMULATION_MODE, False),
        )

        current_scan_interval = self.config_entry.options.get(
            CONF_SCAN_INTERVAL,
            self.config_entry.data.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
        )

        current_log_level = self.config_entry.options.get(
            CONF_LOG_LEVEL,
            self.config_entry.data.get(CONF_LOG_LEVEL, DEFAULT_LOG_LEVEL),
        )

        current_discovery_timeout = self.config_entry.options.get(
            CONF_DISCOVERY_TIMEOUT,
            self.config_entry.data.get(CONF_DISCOVERY_TIMEOUT, DEFAULT_DISCOVERY_TIMEOUT),
        )

        current_push_token = self.config_entry.options.get(
            "push_token",
            self.config_entry.data.get("push_token", ""),
        )

        current_push_ws_url = self.config_entry.options.get(
            "push_ws_url",
            self.config_entry.data.get("push_ws_url", ""),
        )

        current_push_ws_token = self.config_entry.options.get(
            "push_ws_token",
            self.config_entry.data.get("push_ws_token", ""),
        )

        current_push_auth_method = self.config_entry.options.get(
            "push_auth_method",
            self.config_entry.data.get("push_auth_method", "token"),
        )

        current_allow_diagnostics = self.config_entry.options.get(
            CONF_ALLOW_DIAGNOSTICS,
            self.config_entry.data.get(CONF_ALLOW_DIAGNOSTICS, DEFAULT_ALLOW_DIAGNOSTICS),
        )

        options_schema = vol.Schema(
            {
                # Standard settings — shown by default
                vol.Optional(
                    CONF_SCAN_INTERVAL,
                    default=current_scan_interval,
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(min=5, max=300, step=1, unit_of_measurement="s")
                ),
                vol.Optional(
                    CONF_SIMULATION_MODE,
                    default=current_simulation_mode,
                ): bool,
                vol.Optional(
                    CONF_ALLOW_DIAGNOSTICS,
                    default=current_allow_diagnostics,
                ): bool,
                vol.Optional(
                    CONF_LOG_LEVEL,
                    default=current_log_level,
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=[
                            selector.SelectOptionDict(value="debug", label="Debug"),
                            selector.SelectOptionDict(value="info", label="Info"),
                            selector.SelectOptionDict(value="warning", label="Warning"),
                            selector.SelectOptionDict(value="error", label="Error"),
                        ],
                        mode=selector.SelectSelectorMode.LIST,
                    )
                ),
                vol.Optional(
                    CONF_DISCOVERY_TIMEOUT,
                    default=current_discovery_timeout,
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=0.5, max=10.0, step=0.5, unit_of_measurement="s"
                    )
                ),
                # Advanced: Push Webhook — collapsed by default
                vol.Required("push_webhook"): section(
                    vol.Schema(
                        {
                            vol.Optional(
                                "push_ws_url", default=current_push_ws_url
                            ): selector.TextSelector(
                                selector.TextSelectorConfig(
                                    multiline=False,
                                    type=selector.TextSelectorType.URL,
                                ),
                            ),
                            vol.Optional(
                                "push_auth_method", default=current_push_auth_method
                            ): selector.SelectSelector(
                                selector.SelectSelectorConfig(
                                    options=[
                                        selector.SelectOptionDict(value="token", label="Token"),
                                        selector.SelectOptionDict(value="bearer", label="Bearer"),
                                        selector.SelectOptionDict(value="hmac", label="HMAC"),
                                    ],
                                    mode=selector.SelectSelectorMode.LIST,
                                )
                            ),
                            vol.Optional(
                                "push_token", default=current_push_token
                            ): selector.TextSelector(
                                selector.TextSelectorConfig(
                                    multiline=False,
                                    type=selector.TextSelectorType.PASSWORD,
                                ),
                            ),
                            vol.Optional(
                                "push_ws_token", default=current_push_ws_token
                            ): selector.TextSelector(
                                selector.TextSelectorConfig(
                                    multiline=False,
                                    type=selector.TextSelectorType.PASSWORD,
                                ),
                            ),
                        }
                    ),
                    {"collapsed": True},
                ),
            }
        )

        return self.async_show_form(  # type: ignore[return-value]
            step_id="init",
            data_schema=options_schema,
        )

    async def _async_update_log_level(self, log_level: str) -> None:
        """Update the log level for the integration."""
        import logging

        logger = logging.getLogger(f"custom_components.{DOMAIN}")
        level_map = {
            "debug": logging.DEBUG,
            "info": logging.INFO,
            "warning": logging.WARNING,
            "error": logging.ERROR,
        }
        logger.setLevel(level_map.get(log_level, logging.INFO))
