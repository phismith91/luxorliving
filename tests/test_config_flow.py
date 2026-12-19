"""Tests for config flow."""

import tempfile
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.helpers.selector import ConstantSelector, TextSelector

from custom_components.luxor_living.config_flow import (
    LuxorLivingConfigFlow,
    pick_project_file,
    save_uploaded_lxp_file,
)
from custom_components.luxor_living.const import (
    CONF_CONNECTION_TYPE,
    CONF_LXP_FILE,
    CONF_PROJECT_SOURCE,
    CONF_SIMULATION_MODE,
    CONNECTION_TYPE_ROUTING,
    CONNECTION_TYPE_TUNNELING,
    PROJECT_SOURCE_DOWNLOAD,
    PROJECT_SOURCE_UPLOAD,
)


@pytest.fixture
def mock_lxp_parser():
    """Mock LXP Parser."""
    with patch("custom_components.luxor_living.config_flow.LXPParser") as mock:
        # Mock the parse_cached classmethod
        mock.parse_cached = AsyncMock()

        # Mock project
        mock_project = MagicMock()
        mock_project.name = "Test Project"
        mock.parse_cached.return_value = mock_project

        yield mock


@pytest.fixture
def mock_hass():
    """Mock Home Assistant instance."""
    hass = MagicMock()
    hass.config.path = MagicMock(return_value="/config/.storage/luxor_living.test.lxp")
    hass.async_add_executor_job = AsyncMock(side_effect=lambda func, *args: func(*args))
    return hass


@pytest.fixture
def mock_file_upload():
    """Mock file upload context manager."""

    @contextmanager
    def mock_process_uploaded_file(hass, file_id):
        # Create a temporary file to simulate the uploaded file
        with tempfile.NamedTemporaryFile(mode="w", suffix=".lxp", delete=False) as f:
            f.write('<?xml version="1.0"?><Project name="Test"><Functions/></Project>')
            temp_path = f.name
        try:
            yield Path(temp_path)
        finally:
            Path(temp_path).unlink(missing_ok=True)

    with patch(
        "custom_components.luxor_living.config_flow.process_uploaded_file",
        mock_process_uploaded_file,
    ):
        yield


class TestLuxorLivingConfigFlow:
    """Test LuxorLiving config flow."""

    @pytest.fixture(autouse=True)
    def patch_unique_id_methods(self):
        """Patch async_set_unique_id and _abort_if_unique_id_configured for all tests."""
        with patch(
            "custom_components.luxor_living.config_flow.LuxorLivingConfigFlow.async_set_unique_id",
            new_callable=AsyncMock,
        ):
            with patch(
                "custom_components.luxor_living.config_flow.LuxorLivingConfigFlow._abort_if_unique_id_configured",
            ):
                yield

    @pytest.mark.asyncio
    @pytest.mark.smoke
    async def test_user_step_offers_both_project_sources(self, mock_hass):
        """Screen 0 asks only where the project comes from."""
        flow = LuxorLivingConfigFlow()
        flow.hass = mock_hass

        result = await flow.async_step_user()

        assert result["type"] == "form"
        assert result["step_id"] == "user"
        schema = result["data_schema"].schema
        assert CONF_PROJECT_SOURCE in schema
        assert CONF_LXP_FILE not in schema
        assert "host" not in schema

        selector_obj = schema[CONF_PROJECT_SOURCE]
        values = [opt["value"] for opt in selector_obj.config["options"]]
        assert values == [PROJECT_SOURCE_DOWNLOAD, PROJECT_SOURCE_UPLOAD]

    @pytest.mark.asyncio
    @pytest.mark.smoke
    async def test_download_source_goes_to_the_download_step(self, mock_hass):
        """Choosing download leads to the gateway/download form."""
        flow = LuxorLivingConfigFlow()
        flow.hass = mock_hass

        result = await flow.async_step_user({CONF_PROJECT_SOURCE: PROJECT_SOURCE_DOWNLOAD})

        assert result["type"] == "form"
        assert result["step_id"] == "download"
        assert "host" in result["data_schema"].schema

    @pytest.mark.asyncio
    @pytest.mark.smoke
    async def test_upload_source_goes_to_the_file_picker(self, mock_hass):
        """Choosing upload leads to the file browser, not the gateway form."""
        flow = LuxorLivingConfigFlow()
        flow.hass = mock_hass

        result = await flow.async_step_user({CONF_PROJECT_SOURCE: PROJECT_SOURCE_UPLOAD})

        assert result["type"] == "form"
        assert result["step_id"] == "upload"
        assert CONF_LXP_FILE in result["data_schema"].schema

    @pytest.mark.asyncio
    async def test_user_step_file_not_found(self, mock_hass, mock_file_upload):
        """Upload step with a file upload error."""
        flow = LuxorLivingConfigFlow()
        flow.hass = mock_hass

        # Mock process_uploaded_file to raise OSError (more specific exception)
        with patch(
            "custom_components.luxor_living.config_flow.process_uploaded_file"
        ) as mock_upload:
            mock_upload.side_effect = OSError("File not found")

            result = await flow.async_step_upload({CONF_LXP_FILE: "019b336bd0ef4a4b"})

        assert result["type"] == "form"
        assert result["step_id"] == "upload"
        assert result["errors"]["base"] == "file_not_found"

    @pytest.mark.asyncio
    async def test_upload_step_valid_file(self, mock_hass, mock_lxp_parser, mock_file_upload):
        """Upload step with a valid LXP file proceeds to the gateway form."""
        flow = LuxorLivingConfigFlow()
        flow.hass = mock_hass

        with patch("custom_components.luxor_living.config_flow.shutil.copy"):
            with patch("pathlib.Path.exists", return_value=True):
                with patch("pathlib.Path.is_file", return_value=True):
                    result = await flow.async_step_upload({CONF_LXP_FILE: "019b336bd0ef4a4b"})

        assert result["type"] == "form"
        assert result["step_id"] == "gateway"
        assert flow._project_name == "Test Project"

    @pytest.mark.asyncio
    async def test_upload_step_invalid_lxp(self, mock_hass, mock_lxp_parser, mock_file_upload):
        """Upload step with invalid LXP file content."""
        flow = LuxorLivingConfigFlow()
        flow.hass = mock_hass

        # Make parser raise ValueError (more specific exception)
        mock_lxp_parser.parse_cached.side_effect = ValueError("Invalid XML")

        with patch("custom_components.luxor_living.config_flow.shutil.copy"):
            with patch("pathlib.Path.exists", return_value=True):
                with patch("pathlib.Path.is_file", return_value=True):
                    result = await flow.async_step_upload({CONF_LXP_FILE: "019b336bd0ef4a4b"})

        assert result["type"] == "form"
        assert result["errors"]["base"] == "invalid_lxp"

    @pytest.mark.asyncio
    async def test_download_step_creates_entry(self, mock_hass):
        """A successful download creates the entry with the stored file path."""
        flow = LuxorLivingConfigFlow()
        flow.hass = mock_hass

        with patch.object(
            flow,
            "_async_download_project",
            new=AsyncMock(return_value=b"<project/>"),
        ) as download:
            flow._lxp_file = "/config/.storage/luxor_living.download.luxorProject.lxp"
            flow._project_name = "Downloaded Project"
            result = await flow.async_step_download(
                {
                    "host": "192.168.1.167",
                    "username": "admin",
                    "password": "secret",
                    CONF_CONNECTION_TYPE: CONNECTION_TYPE_TUNNELING,
                    CONF_SIMULATION_MODE: False,
                }
            )

        download.assert_awaited_once()
        assert result["type"] == "create_entry"
        assert result["data"]["host"] == "192.168.1.167"
        assert result["data"][CONF_LXP_FILE] == flow._lxp_file

    @pytest.mark.asyncio
    async def test_download_step_reports_authentication_error(self, mock_hass):
        """Bad credentials keep the user on the download form."""
        from custom_components.luxor_living.rest_client import AuthenticationError

        flow = LuxorLivingConfigFlow()
        flow.hass = mock_hass

        with patch.object(
            flow,
            "_async_download_project",
            new=AsyncMock(side_effect=AuthenticationError("bad")),
        ):
            result = await flow.async_step_download(
                {
                    "host": "192.168.1.167",
                    "username": "admin",
                    "password": "wrong",
                    CONF_CONNECTION_TYPE: CONNECTION_TYPE_TUNNELING,
                }
            )

        assert result["type"] == "form"
        assert result["step_id"] == "download"
        assert result["errors"]["base"] == "invalid_auth"

    @pytest.mark.asyncio
    async def test_download_falls_back_to_upload_without_the_endpoint(self, mock_hass):
        """Older firmware has no /rest/project: fall back to the file picker."""
        from custom_components.luxor_living.rest_client import ProjectFileUnsupportedError

        flow = LuxorLivingConfigFlow()
        flow.hass = mock_hass

        with patch.object(
            flow,
            "_async_download_project",
            new=AsyncMock(side_effect=ProjectFileUnsupportedError("404")),
        ):
            result = await flow.async_step_download(
                {
                    "host": "192.168.1.167",
                    "username": "admin",
                    "password": "secret",
                    CONF_CONNECTION_TYPE: CONNECTION_TYPE_TUNNELING,
                }
            )

        assert result["type"] == "form"
        assert result["step_id"] == "upload"
        assert CONF_LXP_FILE in result["data_schema"].schema
        # The gateway details are kept so the user does not re-enter them.
        assert flow._gateway["host"] == "192.168.1.167"

    @pytest.mark.asyncio
    async def test_gateway_step_show_form(self, mock_hass, mock_lxp_parser):
        """Test showing gateway form."""
        flow = LuxorLivingConfigFlow()
        flow.hass = mock_hass
        flow._lxp_file = "/test.lxp"
        flow._project_name = "Test Project"

        result = await flow.async_step_gateway()

        assert result["type"] == "form"
        assert result["step_id"] == "gateway"
        assert "host" in result["data_schema"].schema

    @pytest.mark.asyncio
    async def test_gateway_step_create_entry_tunneling(self, mock_hass, mock_lxp_parser):
        """Test creating entry with tunneling mode."""
        flow = LuxorLivingConfigFlow()
        flow.hass = mock_hass
        flow._lxp_file = "/test.lxp"
        flow._project_name = "Test Project"

        with patch.object(flow, "_validate_credentials", return_value=True):
            result = await flow.async_step_gateway(
                {
                    "host": "192.168.1.3",
                    "port": 3671,
                    "username": "admin",
                    "password": "admin",
                    CONF_CONNECTION_TYPE: CONNECTION_TYPE_TUNNELING,
                    CONF_SIMULATION_MODE: False,
                }
            )

        assert result["type"] == "create_entry"
        assert result["title"] == "LUXORliving (Test Project)"
        assert result["data"]["host"] == "192.168.1.3"
        assert result["data"][CONF_CONNECTION_TYPE] == CONNECTION_TYPE_TUNNELING

    @pytest.mark.asyncio
    async def test_gateway_step_create_entry_routing(self, mock_hass, mock_lxp_parser):
        """Test creating entry with routing mode."""
        flow = LuxorLivingConfigFlow()
        flow.hass = mock_hass
        flow._lxp_file = "/test.lxp"
        flow._project_name = "Test Project"

        with patch("socket.create_connection"):
            result = await flow.async_step_gateway(
                {
                    "host": "224.0.23.12",
                    "port": 3671,
                    "username": "admin",
                    "password": "admin",
                    CONF_CONNECTION_TYPE: CONNECTION_TYPE_ROUTING,
                    CONF_SIMULATION_MODE: False,
                }
            )

        assert result["type"] == "create_entry"
        assert result["data"][CONF_CONNECTION_TYPE] == CONNECTION_TYPE_ROUTING

    @pytest.mark.asyncio
    async def test_gateway_step_simulation_mode(self, mock_hass, mock_lxp_parser):
        """Test creating entry with simulation mode."""
        flow = LuxorLivingConfigFlow()
        flow.hass = mock_hass
        flow._lxp_file = "/test.lxp"
        flow._project_name = "Test Project"

        result = await flow.async_step_gateway(
            {
                "host": "localhost",
                "port": 3671,
                "username": "admin",
                "password": "admin",
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_TUNNELING,
                CONF_SIMULATION_MODE: True,
            }
        )

        assert result["type"] == "create_entry"
        assert result["data"][CONF_SIMULATION_MODE] is True

    @pytest.mark.asyncio
    async def test_full_flow_with_file_selector(self, mock_hass, mock_lxp_parser, mock_file_upload):
        """Test complete flow from file upload to entry creation."""
        flow = LuxorLivingConfigFlow()
        flow.hass = mock_hass

        # Step 1: Show user form, choose the upload path
        result = await flow.async_step_user()
        assert result["type"] == "form"
        assert result["step_id"] == "user"

        result = await flow.async_step_user({CONF_PROJECT_SOURCE: PROJECT_SOURCE_UPLOAD})
        assert result["step_id"] == "upload"

        # Step 2: Submit file upload (with file ID from FileSelector)
        with patch("custom_components.luxor_living.config_flow.shutil.copy"):
            with patch("pathlib.Path.exists", return_value=True):
                with patch("pathlib.Path.is_file", return_value=True):
                    result = await flow.async_step_upload(
                        {CONF_LXP_FILE: "019b336bd0ef4a4b4b3318d08a60e437"}
                    )

        assert result["type"] == "form"
        assert result["step_id"] == "gateway"

        # Step 3: Submit gateway config
        with patch.object(flow, "_validate_credentials", return_value=True):
            result = await flow.async_step_gateway(
                {
                    "host": "192.168.1.3",
                    "port": 3671,
                    "username": "admin",
                    "password": "admin",
                    CONF_CONNECTION_TYPE: CONNECTION_TYPE_TUNNELING,
                    CONF_SIMULATION_MODE: False,
                }
            )

        assert result["type"] == "create_entry"
        assert result["title"] == "LUXORliving (Test Project)"


class TestGatewayHostFromLxpFile:
    """The uploaded project names the gateway, so step 2 must not ask again."""

    @staticmethod
    def _project(name="Test Project", host="192.168.1.167", from_file=True):
        project = MagicMock()
        project.name = name
        project.gateway_address = host
        project.gateway_port = 3671
        project.gateway_address_from_file = from_file
        return project

    @pytest.mark.asyncio
    async def test_upload_locks_host_from_project_file(
        self, mock_hass, mock_lxp_parser, mock_file_upload
    ):
        """A project with an adapter address shows a read-only host field."""
        mock_lxp_parser.parse_cached.return_value = self._project()
        flow = LuxorLivingConfigFlow()
        flow.hass = mock_hass

        with (
            patch.object(flow, "async_step_gateway", new=AsyncMock(return_value={"type": "form"})),
            patch("custom_components.luxor_living.config_flow.shutil.copy"),
            patch("pathlib.Path.exists", return_value=True),
            patch("pathlib.Path.is_file", return_value=True),
        ):
            await flow.async_step_upload({CONF_LXP_FILE: "upload-id"})

        assert flow._lxp_gateway_host == "192.168.1.167"

        result = await flow.async_step_gateway()
        schema = result["data_schema"].schema
        host_key = next(key for key in schema if str(key) == "host")
        assert isinstance(schema[host_key], ConstantSelector)
        assert schema[host_key].config["value"] == "192.168.1.167"
        # The default guarantees the value is submitted even if the frontend
        # omits a disabled field.
        assert host_key.default() == "192.168.1.167"

    @pytest.mark.asyncio
    async def test_no_adapter_keeps_host_editable(self, mock_hass, mock_lxp_parser):
        """Without an address in the file the user still enters it."""
        mock_lxp_parser.parse_cached.return_value = self._project(from_file=False)
        flow = LuxorLivingConfigFlow()
        flow.hass = mock_hass

        with (
            patch("pathlib.Path.exists", return_value=True),
            patch("pathlib.Path.is_file", return_value=True),
        ):
            project_name = await flow._validate_lxp_file("/test.lxp")

        assert project_name == "Test Project"
        assert flow._lxp_gateway_host is None

        result = await flow.async_step_gateway()
        schema = result["data_schema"].schema
        host_key = next(key for key in schema if str(key) == "host")
        assert isinstance(schema[host_key], TextSelector)

    @pytest.mark.asyncio
    async def test_download_fallback_keeps_entered_host(self, mock_hass, mock_lxp_parser):
        """A host entered on the download screen wins over the project file."""
        mock_lxp_parser.parse_cached.return_value = self._project()
        flow = LuxorLivingConfigFlow()
        flow.hass = mock_hass
        flow._gateway = {"host": "10.9.9.9"}

        with (
            patch("pathlib.Path.exists", return_value=True),
            patch("pathlib.Path.is_file", return_value=True),
        ):
            await flow._validate_lxp_file("/test.lxp")

        assert flow._lxp_gateway_host is None
        result = await flow.async_step_gateway()
        schema = result["data_schema"].schema
        host_key = next(key for key in schema if str(key) == "host")
        assert isinstance(schema[host_key], TextSelector)

    @pytest.mark.asyncio
    async def test_download_ignores_project_address_for_host(self, mock_hass, mock_lxp_parser):
        """The host the user typed wins over whatever the project file lists."""
        flow = LuxorLivingConfigFlow()
        flow.hass = mock_hass
        flow._lxp_gateway_host = "192.168.1.167"

        with (
            patch("custom_components.luxor_living.config_flow.async_get_clientsession"),
            patch("custom_components.luxor_living.config_flow.BAOSRestClient") as client_cls,
            patch("custom_components.luxor_living.config_flow.Path") as path_cls,
        ):
            client = client_cls.return_value.__aenter__.return_value
            client.login = AsyncMock()
            client.list_project_files = AsyncMock(return_value=[{"name": "luxorProject.lxp"}])
            client.fetch_project_file = AsyncMock(return_value=b"<project/>")
            path_cls.return_value.write_bytes = MagicMock()

            await flow._async_download_project(
                host="10.1.2.3",
                username="admin",
                password="admin",
                connection_type=CONNECTION_TYPE_TUNNELING,
            )

        assert flow._lxp_gateway_host is None


class TestReauthFlow:
    """Tests for the reauthentication flow."""

    @pytest.fixture
    def mock_reauth_entry(self):
        """Return a mock config entry for reauthentication."""
        entry = MagicMock()
        entry.data = {"host": "192.168.1.3", "username": "admin", "password": "old"}
        return entry

    @pytest.mark.asyncio
    async def test_reauth_shows_confirm_form(self, mock_hass, mock_reauth_entry):
        """async_step_reauth delegates straight to reauth_confirm form."""
        flow = LuxorLivingConfigFlow()
        flow.hass = mock_hass

        with patch.object(flow, "_get_reauth_entry", return_value=mock_reauth_entry):
            result = await flow.async_step_reauth({})

        assert result["type"] == "form"
        assert result["step_id"] == "reauth_confirm"

    @pytest.mark.asyncio
    async def test_reauth_confirm_invalid_credentials(self, mock_hass, mock_reauth_entry):
        """Bad credentials return form with invalid_auth error."""
        flow = LuxorLivingConfigFlow()
        flow.hass = mock_hass

        with patch.object(flow, "_get_reauth_entry", return_value=mock_reauth_entry):
            with patch.object(flow, "_validate_credentials", side_effect=Exception("auth failed")):
                result = await flow.async_step_reauth_confirm(
                    {"username": "admin", "password": "wrong"}
                )

        assert result["type"] == "form"
        assert result["errors"]["base"] == "invalid_auth"

    @pytest.mark.asyncio
    async def test_reauth_confirm_success(self, mock_hass, mock_reauth_entry):
        """Valid credentials update the entry and abort the flow."""
        flow = LuxorLivingConfigFlow()
        flow.hass = mock_hass

        with patch.object(flow, "_get_reauth_entry", return_value=mock_reauth_entry):
            with patch.object(flow, "_validate_credentials", return_value=None):
                with patch.object(
                    flow,
                    "async_update_and_abort",
                    create=True,
                    return_value={"type": "abort", "reason": "reauth_successful"},
                ) as mock_update:
                    result = await flow.async_step_reauth_confirm(
                        {"username": "admin", "password": "newpass"}
                    )

        assert result["type"] == "abort"
        mock_update.assert_called_once()
        _, kwargs = mock_update.call_args
        assert kwargs["data_updates"]["password"] == "newpass"


class TestReconfigureFlow:
    """Tests for the reconfigure flow (update LXP file without re-entering credentials)."""

    @pytest.fixture
    def mock_reconfigure_entry(self):
        """Return a mock config entry for reconfiguration."""
        entry = MagicMock()
        entry.data = {"lxp_file": "/old/path.lxp"}
        return entry

    @pytest.mark.asyncio
    async def test_reconfigure_shows_form(self, mock_hass, mock_reconfigure_entry):
        """async_step_reconfigure shows the LXP file form."""
        flow = LuxorLivingConfigFlow()
        flow.hass = mock_hass

        with patch.object(flow, "_get_reconfigure_entry", return_value=mock_reconfigure_entry):
            result = await flow.async_step_reconfigure()

        assert result["type"] == "form"
        assert result["step_id"] == "reconfigure"

    @pytest.mark.asyncio
    async def test_reconfigure_invalid_lxp(self, mock_hass, mock_reconfigure_entry):
        """Invalid LXP file returns form with invalid_lxp error."""
        flow = LuxorLivingConfigFlow()
        flow.hass = mock_hass

        with patch.object(flow, "_get_reconfigure_entry", return_value=mock_reconfigure_entry):
            with patch(
                "custom_components.luxor_living.config_flow.save_uploaded_lxp_file",
                return_value="/some/path.lxp",
            ):
                with patch.object(flow, "_validate_lxp_file", side_effect=ValueError("bad xml")):
                    result = await flow.async_step_reconfigure({"lxp_file": "bad-file-id"})

        assert result["type"] == "form"
        assert result["errors"]["base"] == "invalid_lxp"

    @pytest.mark.asyncio
    async def test_reconfigure_success(self, mock_hass, mock_reconfigure_entry, mock_file_upload):
        """Valid LXP file updates the config entry and aborts."""
        flow = LuxorLivingConfigFlow()
        flow.hass = mock_hass

        with patch.object(flow, "_get_reconfigure_entry", return_value=mock_reconfigure_entry):
            with patch.object(flow, "_validate_lxp_file", return_value="New Project"):
                with patch(
                    "custom_components.luxor_living.config_flow.save_uploaded_lxp_file",
                    return_value="/new/path.lxp",
                ):
                    with patch.object(
                        flow,
                        "async_update_and_abort",
                        create=True,
                        return_value={"type": "abort", "reason": "reconfigure_successful"},
                    ) as mock_update:
                        result = await flow.async_step_reconfigure({"lxp_file": "new-file-id"})

        assert result["type"] == "abort"
        mock_update.assert_called_once()
        _, kwargs = mock_update.call_args
        assert kwargs["data_updates"]["lxp_file"] == "/new/path.lxp"


@pytest.mark.smoke
class TestRoutingReachabilityCheck:
    """Routing gateway reachability check must not block the loop or leak the socket."""

    @pytest.fixture(autouse=True)
    def patch_unique_id_methods(self):
        """Patch unique-id helpers (context is a mappingproxy on a bare flow)."""
        with (
            patch(
                "custom_components.luxor_living.config_flow.LuxorLivingConfigFlow.async_set_unique_id",
                new_callable=AsyncMock,
            ),
            patch(
                "custom_components.luxor_living.config_flow.LuxorLivingConfigFlow._abort_if_unique_id_configured",
            ),
        ):
            yield

    @pytest.mark.asyncio
    async def test_routing_socket_is_closed(self, mock_hass, mock_lxp_parser):
        """The probe socket must be closed after the reachability check."""
        flow = LuxorLivingConfigFlow()
        flow.hass = mock_hass
        flow._lxp_file = "/test.lxp"
        flow._project_name = "Test Project"

        mock_sock = MagicMock()
        with patch("socket.create_connection", return_value=mock_sock):
            await flow.async_step_gateway(
                {
                    "host": "224.0.23.12",
                    "port": 3671,
                    "username": "admin",
                    "password": "admin",
                    CONF_CONNECTION_TYPE: CONNECTION_TYPE_ROUTING,
                    CONF_SIMULATION_MODE: False,
                }
            )

        mock_sock.close.assert_called_once()

    @pytest.mark.asyncio
    async def test_routing_check_runs_in_executor(self, mock_lxp_parser):
        """Blocking socket check must be offloaded via async_add_executor_job."""
        flow = LuxorLivingConfigFlow()
        hass = MagicMock()
        hass.config.path = MagicMock(return_value="/config/.storage/x.lxp")
        hass.async_add_executor_job = AsyncMock(side_effect=lambda func, *a: func(*a))
        flow.hass = hass
        flow._lxp_file = "/test.lxp"
        flow._project_name = "Test Project"

        with patch("socket.create_connection", return_value=MagicMock()):
            await flow.async_step_gateway(
                {
                    "host": "224.0.23.12",
                    "port": 3671,
                    "username": "admin",
                    "password": "admin",
                    CONF_CONNECTION_TYPE: CONNECTION_TYPE_ROUTING,
                    CONF_SIMULATION_MODE: False,
                }
            )

        hass.async_add_executor_job.assert_called()


@pytest.mark.parametrize(
    ("names", "expected"),
    [
        (["luxorProject.lxp", "dpconfig.json"], "luxorProject.lxp"),
        (["project.lxp", "dpconfig.json"], "project.lxp"),
        (["LUXORPROJECT.LXP", "x.lxu"], "LUXORPROJECT.LXP"),
        (["a.lxp", "b.lxp"], None),
        (["dpconfig.json", "backup.lxu"], None),
        ([], None),
    ],
)
def test_pick_project_file(names, expected):
    """Only .lxp is the project; refuse to guess when ambiguous."""
    assert pick_project_file(names) == expected


def test_uploads_with_same_timestamp_prefix_get_own_files():
    hass = MagicMock()
    hass.config.path = lambda p: p
    with (
        patch("custom_components.luxor_living.config_flow.process_uploaded_file"),
        patch("custom_components.luxor_living.config_flow.shutil.copy"),
    ):
        first = save_uploaded_lxp_file(hass, "01a27fe2d408a07978519f6c13903afa")
        second = save_uploaded_lxp_file(hass, "01a27fe2dbd8f45d00e1efe850dc3bd5")
    assert first != second
