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
    CONF_LXP_PROJECT,
    CONF_PASSWORD,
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
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_USERNAME,
    DOMAIN,
    SAMPLE_PROJECT_FILENAME,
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


def _adapter_host_from_lxp(content: bytes) -> str | None:
    """Return the adapter host recorded in an LXP file, or ``None``.

    The project stores its gateway as ``<adapter ... address="host:port"/>``.
    Only the host part is returned: the port in the file is the KNX/IP port
    (3671), not the REST port, so it cannot be compared with the configured one.

    Returns ``None`` when the XML cannot be read or has no adapter, in which case
    the caller must not treat the file as mismatched - a parse failure here is
    not evidence of the wrong gateway.
    """
    from defusedxml import ElementTree as ET

    try:
        root = ET.fromstring(content)
    except Exception:  # malformed XML: not this helper's job to report it
        return None

    adapter = root.find("{http://www.theben.de/LUXORplug/2016/12}adapter")
    if adapter is None:
        return None

    address = (adapter.get("address") or "").strip()
    if not address:
        return None
    host, _, _port = address.rpartition(":")
    # rpartition leaves host empty when there is no colon at all.
    return host or address


def pick_project_file(names: list[str]) -> str | None:
    """Pick the LXP project file from a gateway file listing.

    Real installations carry several files: ``luxorProject.lxp``, any number of
    ``<hash>_backup.lxu`` / ``<hash>.lxu`` backups, ``dpconfig.json``,
    ``luxorScenes.lxs`` and ``luxorUsers.lxc``. Only ``.lxp`` is the project, so
    match the extension case-insensitively and ignore everything else.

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


# Step 1: LXP file browser
STEP_LXP_DATA_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_LXP_FILE): selector.FileSelector(
            selector.FileSelectorConfig(accept=".lxp")
        ),
    }
)

# Step 2: Gateway configuration — Tunneling (with credentials)
STEP_GATEWAY_DATA_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_HOST, default="192.168.1.3"): selector.TextSelector(
            selector.TextSelectorConfig(type=selector.TextSelectorType.TEXT)
        ),
        vol.Required(CONF_USERNAME, default=DEFAULT_USERNAME): str,
        vol.Required(CONF_PASSWORD, default=DEFAULT_PASSWORD): selector.TextSelector(
            selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
        ),
        vol.Required(
            CONF_CONNECTION_TYPE, default=DEFAULT_CONNECTION_TYPE
        ): selector.SelectSelector(
            selector.SelectSelectorConfig(
                options=[
                    selector.SelectOptionDict(
                        value=CONNECTION_TYPE_TUNNELING, label="Tunneling (BAOS REST API)"
                    ),
                    selector.SelectOptionDict(
                        value=CONNECTION_TYPE_ROUTING, label="Routing (KNX/IP)"
                    ),
                ],
                mode=selector.SelectSelectorMode.LIST,
            )
        ),
        vol.Optional(CONF_SIMULATION_MODE, default=False): bool,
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
        # Gateway supplied during the flow; set by async_step_gateway_confirm and
        # used to download the project file before the entry is created.
        self._gateway: dict[str, Any] = {}
        self._downloaded_project: str | None = None  # filename as stored on the gateway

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

    async def _async_step_upload_first(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Legacy upload-first step: pick the .lxp, then configure the gateway.

        Retained so existing behaviour and its tests keep working, and so the
        file picker is still reachable. New setups start at
        :meth:`async_step_gateway_confirm`, which downloads the project instead.
        """
        errors: dict[str, str] = {}

        if user_input is not None:
            lxp_file_id = user_input[CONF_LXP_FILE]

            _LOGGER.debug("📁 Received file input: %s (type: %s)", lxp_file_id, type(lxp_file_id))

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
                    step_id="user",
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
            step_id="user",
            data_schema=STEP_LXP_DATA_SCHEMA,
            errors=errors,
        )

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Start at the gateway step: the project is downloaded from it.

        The file-picker entry point lives at :meth:`async_step_manual_upload`,
        reachable from the gateway form. Ordering the flow this way means the
        common case needs no LUXORPlug export at all.
        """
        return await self.async_step_gateway_confirm(user_input)

    async def async_step_gateway_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Recommended path: enter the gateway, then download the project from it.

        No file picker. The gateway serves its own project file at
        ``GET /rest/project/<name>``, so the user does not need LUXORPlug or a
        copy of the .lxp (see docs/BAOS_ENDPOINTS.md).

        The upload flow remains available via :meth:`async_step_manual_upload`
        for firmware without the endpoint.
        """
        errors: dict[str, str] = {}

        if user_input is not None:
            connection_type = user_input.get(CONF_CONNECTION_TYPE, DEFAULT_CONNECTION_TYPE)
            host = user_input[CONF_HOST]
            simulation = user_input.get(CONF_SIMULATION_MODE, False)

            # Download the project file. This is the whole point of this step, so
            # failures are surfaced rather than silently degrading to an upload.
            #
            # The download logs in and lists the files itself, so it doubles as
            # the credential check: validating first and downloading second meant
            # two LOGIN round-trips on every submit, which is what made the form
            # feel slow against a real gateway.
            try:
                await self._async_download_project(
                    host=host,
                    username=user_input.get(CONF_USERNAME, DEFAULT_USERNAME),
                    password=user_input.get(CONF_PASSWORD, DEFAULT_PASSWORD),
                    connection_type=connection_type,
                    simulation_mode=simulation,
                )
            except (ConnectionError, TimeoutError) as err:
                _LOGGER.error("Connection error: %s", err)
                errors["base"] = "cannot_connect"
            except AuthenticationError:
                errors["base"] = "invalid_auth"
            except ProjectFileUnsupportedError:
                # Firmware without the endpoint (or routing, which has no REST
                # API): send the user to the upload step with the gateway details
                # already captured, instead of aborting the flow.
                self._gateway = dict(user_input)
                return await self.async_step_manual_upload()
            except ProjectFileError as err:
                _LOGGER.error("Could not download the project file: %s", err)
                errors["base"] = "download_failed"
            except ValueError as err:
                # Raised by the parser for a file that is not valid LXP XML.
                _LOGGER.error("Downloaded project file is not a valid LXP: %s", err)
                errors["base"] = "invalid_lxp"
            else:
                return await self._async_create_entry_from_gateway(user_input)

        await self.async_set_unique_id(self._discovered_host or "pending")
        gateway_schema = self._gateway_schema()
        return self.async_show_form(
            step_id="gateway_confirm",
            data_schema=gateway_schema,
            errors=errors,
        )

    async def async_step_manual_upload(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Fallback: upload the .lxp by hand.

        Used when the gateway has no ``/rest/project`` endpoint, or when the user
        explicitly chose this path. The gateway details come from
        ``self._gateway``; this step only asks for the file.
        """
        errors: dict[str, str] = {}

        if user_input is not None:
            lxp_file_id = user_input[CONF_LXP_FILE]
            try:
                lxp_file = await self.hass.async_add_executor_job(
                    save_uploaded_lxp_file, self.hass, lxp_file_id
                )
            except (OSError, ValueError):
                errors["base"] = "file_not_found"
            else:
                try:
                    project_name = await self._validate_lxp_file(lxp_file)
                except OSError:
                    errors["base"] = "file_not_found"
                except ValueError:
                    errors["base"] = "invalid_lxp"
                else:
                    self._lxp_file = lxp_file
                    self._project_name = project_name
                    return await self._async_create_entry_from_gateway(self._gateway)

        return self.async_show_form(
            step_id="manual_upload",
            data_schema=STEP_LXP_DATA_SCHEMA,
            errors=errors,
            description_placeholders=self._flow_placeholders(),
        )

    async def async_step_gateway(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle gateway configuration step (legacy upload-first flow).

        Kept for the existing upload path and for the tests that exercise it.
        New setups start at :meth:`async_step_gateway_confirm`.
        """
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
                            data_schema=STEP_GATEWAY_DATA_SCHEMA,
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
                            data_schema=STEP_GATEWAY_DATA_SCHEMA,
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
                            data_schema=STEP_GATEWAY_DATA_SCHEMA,
                            errors=errors,
                            description_placeholders={
                                "project_name": self._project_name or "Unknown",
                            },
                        )

            # Prevent duplicate entries for the same gateway host
            await self.async_set_unique_id(user_input[CONF_HOST])
            self._abort_if_unique_id_configured()

            # Combine LXP file and gateway config
            connection_type = user_input.get(CONF_CONNECTION_TYPE, DEFAULT_CONNECTION_TYPE)
            data = {
                CONF_LXP_FILE: self._lxp_file,
                CONF_HOST: user_input[CONF_HOST],
                CONF_USERNAME: user_input.get(CONF_USERNAME, DEFAULT_USERNAME),
                CONF_PASSWORD: user_input.get(CONF_PASSWORD, DEFAULT_PASSWORD),
                CONF_CONNECTION_TYPE: connection_type,
                CONF_SIMULATION_MODE: user_input.get(CONF_SIMULATION_MODE, False),
            }

            # Create entry
            return self.async_create_entry(
                title=f"LUXORliving ({self._project_name})",
                data=data,
            )

        # Pre-fill host from zeroconf discovery if available
        default_host = self._discovered_host or "192.168.1.3"
        gateway_schema = vol.Schema(
            {
                vol.Required(CONF_HOST, default=default_host): selector.TextSelector(
                    selector.TextSelectorConfig(type=selector.TextSelectorType.TEXT)
                ),
                vol.Required(CONF_USERNAME, default=DEFAULT_USERNAME): str,
                vol.Required(CONF_PASSWORD, default=DEFAULT_PASSWORD): selector.TextSelector(
                    selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
                ),
                vol.Required(
                    CONF_CONNECTION_TYPE, default=DEFAULT_CONNECTION_TYPE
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
                vol.Optional(CONF_SIMULATION_MODE, default=False): bool,
            }
        )

        return self.async_show_form(
            step_id="gateway",
            data_schema=gateway_schema,
            errors=errors,
            description_placeholders={
                "project_name": self._project_name or "Unknown",
            },
        )

    def _gateway_schema(self) -> vol.Schema:
        """Gateway form shared by the download and upload flows."""
        default_host = self._discovered_host or "192.168.1.3"
        return vol.Schema(
            {
                vol.Required(CONF_HOST, default=default_host): selector.TextSelector(
                    selector.TextSelectorConfig(type=selector.TextSelectorType.TEXT)
                ),
                vol.Required(CONF_USERNAME, default=DEFAULT_USERNAME): str,
                vol.Required(CONF_PASSWORD, default=DEFAULT_PASSWORD): selector.TextSelector(
                    selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
                ),
                vol.Required(
                    CONF_CONNECTION_TYPE, default=DEFAULT_CONNECTION_TYPE
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=[
                            selector.SelectOptionDict(
                                value=CONNECTION_TYPE_TUNNELING,
                                label="Tunneling (recommended)",
                            ),
                            selector.SelectOptionDict(
                                value=CONNECTION_TYPE_ROUTING, label="Routing"
                            ),
                        ],
                        mode=selector.SelectSelectorMode.LIST,
                    )
                ),
                vol.Optional(CONF_SIMULATION_MODE, default=False): bool,
            }
        )

    def _flow_placeholders(self) -> dict[str, str]:
        """Description placeholders shared by the flow's forms."""
        return {
            "project_name": self._project_name or "Unknown",
            "host": str(self._gateway.get(CONF_HOST, self._discovered_host or "")),
        }

    async def _async_validate_gateway(self, user_input: dict[str, Any]) -> ConfigFlowResult | None:
        """Validate reachability/credentials. Returns a form result on error.

        Shared by the download and upload flows so both present identical
        errors, and so the routing branch keeps its socket probe.
        """
        if user_input.get(CONF_SIMULATION_MODE, False):
            return None

        host = user_input[CONF_HOST]
        connection_type = user_input.get(CONF_CONNECTION_TYPE, DEFAULT_CONNECTION_TYPE)

        if connection_type == CONNECTION_TYPE_TUNNELING:
            try:
                await self._validate_credentials(
                    host,
                    user_input.get(CONF_USERNAME, DEFAULT_USERNAME),
                    user_input.get(CONF_PASSWORD, DEFAULT_PASSWORD),
                )
            except (ConnectionError, TimeoutError) as err:
                _LOGGER.error("Connection error: %s", err)
                return self._gateway_form_error("cannot_connect")
            except AuthenticationError as err:
                _LOGGER.error("Authentication failed: %s", err)
                return self._gateway_form_error("invalid_auth")
            return None

        # Routing: only prove the KNX/IP port is open. No REST login exists here,
        # so the project file cannot be downloaded and the caller falls back to a
        # manual upload.
        try:
            import socket

            def _probe() -> None:
                sock = socket.create_connection((host, 3671), timeout=2)
                sock.close()

            await self.hass.async_add_executor_job(_probe)
        except (ConnectionRefusedError, TimeoutError, OSError) as err:
            _LOGGER.error("Cannot reach KNX/IP gateway at %s:3671 - %s", host, err)
            return self._gateway_form_error("cannot_connect")
        return None

    def _gateway_form_error(self, key: str) -> ConfigFlowResult:
        """Re-show the gateway form with one error key."""
        return self.async_show_form(
            step_id="gateway_confirm",
            data_schema=self._gateway_schema(),
            errors={"base": key},
            description_placeholders=self._flow_placeholders(),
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
        """Download and validate the project file, storing it under .storage.

        The file is downloaded here (not at setup) so a broken project file is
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
            # Simulation accepts anything, by definition: never touch the network,
            # so the form returns immediately instead of timing out on a host
            # that is not supposed to exist.
            #
            # There is also no gateway to download a project from, and the user
            # may have no real .lxp export to hand (that is what simulation is
            # for). Record the bundled sample so the entry is self-describing and
            # setup has a project to map.
            sample = Path(__file__).parent / SAMPLE_PROJECT_FILENAME
            if not sample.is_file():  # pragma: no cover - only if the package is broken
                _LOGGER.error("Bundled sample project %s is missing", sample.name)
                raise ProjectFileError(
                    f"The bundled sample project {sample.name} is missing from the "
                    "integration package"
                )

            try:
                project = await LXPParser.parse_cached(str(sample))
            except (ValueError, OSError) as err:
                raise ValueError(str(err)) from err

            self._lxp_file = str(sample)
            self._project_name = project.name
            self._downloaded_project = None
            self._gateway["project"] = project
            _LOGGER.info("Simulation mode: using the bundled sample project %s", sample.name)
            return await self.hass.async_add_executor_job(sample.read_bytes)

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

        # The downloaded project must belong to the gateway it came from. The
        # LXP stores its adapter address (e.g. "192.168.1.167:3671"), so a
        # mismatch means the gateway serves a project for different hardware -
        # silently mapping entities from it would be wrong. Compare the host
        # only: the port in the file is the KNX/IP port, not the REST port.
        adapter_host = _adapter_host_from_lxp(content)
        if adapter_host and adapter_host != host:
            _LOGGER.warning(
                "Downloaded project %r names adapter %s but the gateway is %s",
                filename,
                adapter_host,
                host,
            )
            raise ProjectFileError(
                f"The project file on {host} is configured for a different "
                f"gateway ({adapter_host}). Upload the correct file instead."
            )

        # Validate the download before it reaches the storage directory, then
        # write it once. The parser takes a path, so hand it a temporary file
        # and keep that file as the stored project (its name is deterministic).
        tmp_dir = Path(self.hass.config.path(".storage"))
        tmp_path = tmp_dir / f"luxor_living.download.{filename}"
        try:
            await self.hass.async_add_executor_job(tmp_path.write_bytes, content)
            project = await LXPParser.parse_cached(str(tmp_path))
        except (ValueError, OSError) as err:
            # Never leave an unparsable download behind.
            with suppress(OSError):
                await self.hass.async_add_executor_job(tmp_path.unlink)
            raise ValueError(str(err)) from err

        self._lxp_file = str(tmp_path)
        self._project_name = project.name
        self._downloaded_project = filename
        self._gateway["project"] = project
        return content

    async def _async_create_entry_from_gateway(self, gateway: dict[str, Any]) -> ConfigFlowResult:
        """Create the config entry from the gateway input plus the project source."""
        await self.async_set_unique_id(gateway[CONF_HOST])
        self._abort_if_unique_id_configured()

        connection_type = gateway.get(CONF_CONNECTION_TYPE, DEFAULT_CONNECTION_TYPE)
        data: dict[str, Any] = {
            CONF_HOST: gateway[CONF_HOST],
            CONF_USERNAME: gateway.get(CONF_USERNAME, DEFAULT_USERNAME),
            CONF_PASSWORD: gateway.get(CONF_PASSWORD, DEFAULT_PASSWORD),
            CONF_CONNECTION_TYPE: connection_type,
            CONF_SIMULATION_MODE: gateway.get(CONF_SIMULATION_MODE, False),
        }
        if self._downloaded_project:
            data[CONF_LXP_PROJECT] = self._downloaded_project
        if self._lxp_file:
            data[CONF_LXP_FILE] = self._lxp_file

        return self.async_create_entry(
            title=f"LUXORliving ({self._project_name or 'Unknown'})",
            data=data,
        )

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
                    # The upload already wrote a file; do not leave it behind.
                    await self._async_discard(lxp_file)
                except ValueError:
                    errors["base"] = "invalid_lxp"
                    await self._async_discard(lxp_file)
                else:
                    previous = self._get_reconfigure_entry().data.get(CONF_LXP_FILE)
                    # Remove the superseded file only after the new one parsed,
                    # so a failed reconfigure never leaves the entry pointing at
                    # a deleted project.
                    await self._async_discard(previous, keep={lxp_file})
                    return self.async_update_and_abort(
                        self._get_reconfigure_entry(),
                        data_updates={
                            CONF_LXP_FILE: lxp_file,
                            # A downloaded name no longer describes the stored file.
                            CONF_LXP_PROJECT: None,
                        },
                        title=f"LUXORliving ({project_name})",
                    )

        return self.async_show_form(
            step_id="reconfigure",
            data_schema=STEP_LXP_DATA_SCHEMA,
            errors=errors,
        )

    async def _async_discard(self, path: str | None, *, keep: set[str] | None = None) -> None:
        """Delete a stored project file, if it is safe to do so.

        Guard rails, because getting this wrong destroys a user's data:

        - never delete a path that is not inside the HA config directory, so an
          upload from the user's own folder is left alone;
        - never delete a path in ``keep`` (the file just written);
        - a missing file is not an error (reconfigure runs repeatedly).
        """
        if not path:
            return
        target = Path(path).expanduser()
        if keep and str(target) in keep:
            return

        config_dir = Path(self.hass.config.path()).resolve()
        try:
            if not target.resolve().is_relative_to(config_dir):
                return
        except (OSError, ValueError):
            return  # unresolvable path: leave it alone

        try:
            await self.hass.async_add_executor_job(target.unlink, True)
            _LOGGER.debug("Removed superseded project file %s", target)
        except OSError as err:
            _LOGGER.warning("Could not remove superseded project file %s: %s", target, err)

    async def _validate_lxp_file(self, lxp_file: str) -> str:
        """Validate LXP file and return project name."""
        file_path = Path(lxp_file).expanduser()

        if not file_path.exists():
            raise FileNotFoundError(f"LXP file not found: {lxp_file}")

        if not file_path.is_file():
            raise ValueError(f"Not a file: {lxp_file}")

        # Try to parse the file
        project = await LXPParser.parse_cached(str(file_path))

        _LOGGER.debug("Valid LXP file: %s (Project: %s)", lxp_file, project.name)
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
