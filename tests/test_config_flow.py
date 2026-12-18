"""Tests for config flow."""

import tempfile
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.luxor_living.config_flow import (
    LuxorLivingConfigFlow,
    save_uploaded_lxp_file,
)
from custom_components.luxor_living.const import (
    CONF_CONNECTION_TYPE,
    CONF_LXP_FILE,
    CONF_SIMULATION_MODE,
    CONNECTION_TYPE_ROUTING,
    CONNECTION_TYPE_TUNNELING,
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
    async def test_user_step_show_form(self, mock_hass):
        """The entry point is the gateway form, not the file picker.

        Setup downloads the project from the gateway, so no .lxp upload is
        needed. The upload path remains available at async_step_manual_upload.
        """
        flow = LuxorLivingConfigFlow()
        flow.hass = mock_hass

        result = await flow.async_step_user()

        assert result["type"] == "form"
        assert result["step_id"] == "gateway_confirm"
        assert "host" in result["data_schema"].schema
        assert CONF_LXP_FILE not in result["data_schema"].schema

    @pytest.mark.asyncio
    @pytest.mark.smoke
    async def test_gateway_confirm_downloads_without_a_separate_login(self, mock_hass):
        """One LOGIN per submit: the download doubles as the credential check.

        Validating the connection first and downloading second meant two LOGIN
        round-trips, which is what made the form feel slow on real hardware.
        """
        flow = LuxorLivingConfigFlow()
        flow.hass = mock_hass

        with (
            patch.object(
                flow,
                "_async_download_project",
                new=AsyncMock(return_value=b"<project/>"),
            ) as download,
            patch.object(flow, "_async_validate_gateway", new=AsyncMock()) as validate,
            patch.object(flow, "async_set_unique_id", new=AsyncMock()),
            patch.object(flow, "_abort_if_unique_id_configured"),
            patch.object(
                flow,
                "_async_create_entry_from_gateway",
                new=AsyncMock(return_value={"type": "create_entry"}),
            ),
        ):
            result = await flow.async_step_gateway_confirm(
                {
                    "host": "192.168.1.167",
                    "username": "admin",
                    "password": "secret",
                    CONF_CONNECTION_TYPE: CONNECTION_TYPE_TUNNELING,
                    CONF_SIMULATION_MODE: False,
                }
            )

        assert result == {"type": "create_entry"}
        assert download.await_count == 1
        # A second connection probe would mean a second LOGIN round-trip.
        validate.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_gateway_confirm_simulation_mode_skips_the_download(self, mock_hass):
        """Simulation must not touch the network, so the form returns instantly."""
        flow = LuxorLivingConfigFlow()
        flow.hass = mock_hass

        with (
            patch("custom_components.luxor_living.config_flow.BAOSRestClient") as client_cls,
            patch.object(flow, "async_set_unique_id", new=AsyncMock()),
            patch.object(flow, "_abort_if_unique_id_configured"),
        ):
            result = await flow._async_download_project(
                host="192.0.2.1",
                username="admin",
                password="secret",
                connection_type=CONNECTION_TYPE_TUNNELING,
                simulation_mode=True,
            )

        # Simulation never contacts the gateway, so no REST client is built.
        client_cls.assert_not_called()
        # It does return the bundled sample, so setup has a project to map.
        assert result
        assert flow._lxp_file is not None

    @pytest.mark.asyncio
    @pytest.mark.smoke
    async def test_simulation_mode_uses_the_bundled_sample_project(self, mock_hass):
        """Simulation has no gateway and may have no .lxp, so it ships a sample.

        Without this, setup aborted with "No LXP project configured" and the
        entry failed with ConfigEntryError.
        """
        from pathlib import Path

        from custom_components.luxor_living.const import SAMPLE_PROJECT_FILENAME

        flow = LuxorLivingConfigFlow()
        flow.hass = mock_hass
        mock_hass.async_add_executor_job = AsyncMock(side_effect=lambda f, *a: f(*a))

        content = await flow._async_download_project(
            host="127.0.0.1",
            username="admin",
            password="secret",
            connection_type=CONNECTION_TYPE_TUNNELING,
            simulation_mode=True,
        )

        assert content, "simulation must return the sample project bytes"
        assert flow._lxp_file is not None
        assert Path(flow._lxp_file).name == SAMPLE_PROJECT_FILENAME
        assert Path(flow._lxp_file).is_file()
        # The project name is read from the sample, so the entry title is useful.
        assert flow._project_name
        # No download happened, so there is nothing to re-fetch at setup time.
        assert flow._downloaded_project is None

    @pytest.mark.asyncio
    async def test_bundled_sample_project_maps_every_platform(self):
        """The sample must actually exercise the mapper, not just parse."""
        from custom_components.luxor_living import _bundled_sample_project
        from custom_components.luxor_living.entity_mapper import EntityMapper
        from custom_components.luxor_living.lxp_parser import LXPParser

        project = await LXPParser.parse_cached(str(_bundled_sample_project()))
        mapper = EntityMapper(project)
        platforms = {e.platform.value for e in mapper.entities if e.entity_type != "health"}

        assert platforms == {
            "light",
            "cover",
            "binary_sensor",
            "sensor",
            "climate",
        }

    @pytest.mark.asyncio
    async def test_gateway_confirm_reports_download_failure(self, mock_hass):
        """A failed download is reported on the form, not silently degraded."""
        from custom_components.luxor_living.rest_client import ProjectFileError

        flow = LuxorLivingConfigFlow()
        flow.hass = mock_hass

        with (
            patch.object(
                flow,
                "_async_download_project",
                new=AsyncMock(side_effect=ProjectFileError("boom")),
            ),
            patch.object(flow, "async_set_unique_id", new=AsyncMock()),
        ):
            result = await flow.async_step_gateway_confirm(
                {
                    "host": "192.168.1.167",
                    "username": "admin",
                    "password": "secret",
                    CONF_CONNECTION_TYPE: CONNECTION_TYPE_TUNNELING,
                    CONF_SIMULATION_MODE: False,
                }
            )

        assert result["type"] == "form"
        assert result["errors"] == {"base": "download_failed"}

    @pytest.mark.asyncio
    async def test_manual_upload_step_show_form(self, mock_hass):
        """The upload fallback still offers the file picker."""
        flow = LuxorLivingConfigFlow()
        flow.hass = mock_hass

        result = await flow.async_step_manual_upload()

        assert result["type"] == "form"
        assert result["step_id"] == "manual_upload"
        assert CONF_LXP_FILE in result["data_schema"].schema

    @pytest.mark.asyncio
    async def test_user_step_file_not_found(self, mock_hass, mock_file_upload):
        """Uploading a file that cannot be read reports file_not_found."""
        flow = LuxorLivingConfigFlow()
        flow.hass = mock_hass

        # Mock process_uploaded_file to raise OSError (more specific exception)
        with patch(
            "custom_components.luxor_living.config_flow.process_uploaded_file"
        ) as mock_upload:
            mock_upload.side_effect = OSError("File not found")

            result = await flow.async_step_manual_upload({CONF_LXP_FILE: "019b336bd0ef4a4b"})

        assert result["type"] == "form"
        assert result["errors"]["base"] == "file_not_found"

    @pytest.mark.asyncio
    async def test_user_step_valid_file(self, mock_hass, mock_lxp_parser, mock_file_upload):
        """A valid LXP upload creates the entry using the captured gateway."""
        flow = LuxorLivingConfigFlow()
        flow.hass = mock_hass
        # The gateway details come from the earlier gateway_confirm step.
        flow._gateway = {
            "host": "192.168.1.3",
            CONF_CONNECTION_TYPE: CONNECTION_TYPE_TUNNELING,
            "username": "admin",
            "password": "admin",
        }

        with patch("custom_components.luxor_living.config_flow.shutil.copy"):
            with patch("pathlib.Path.exists", return_value=True):
                with patch("pathlib.Path.is_file", return_value=True):
                    result = await flow.async_step_manual_upload(
                        {CONF_LXP_FILE: "019b336bd0ef4a4b"}
                    )

        assert result["type"] == "create_entry"
        assert result["data"]["host"] == "192.168.1.3"
        assert result["data"][CONF_LXP_FILE].endswith(".lxp")
        assert flow._project_name == "Test Project"

    @pytest.mark.asyncio
    async def test_user_step_invalid_lxp(self, mock_hass, mock_lxp_parser, mock_file_upload):
        """An unparsable upload reports invalid_lxp."""
        flow = LuxorLivingConfigFlow()
        flow.hass = mock_hass

        # Make parser raise ValueError (more specific exception)
        mock_lxp_parser.parse_cached.side_effect = ValueError("Invalid XML")

        with patch("custom_components.luxor_living.config_flow.shutil.copy"):
            with patch("pathlib.Path.exists", return_value=True):
                with patch("pathlib.Path.is_file", return_value=True):
                    result = await flow.async_step_manual_upload(
                        {CONF_LXP_FILE: "019b336bd0ef4a4b"}
                    )

        assert result["type"] == "form"
        assert result["errors"]["base"] == "invalid_lxp"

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
        """Complete legacy upload flow: pick a file, then configure the gateway."""
        flow = LuxorLivingConfigFlow()
        flow.hass = mock_hass

        # Step 1: Show the upload form (the fallback branch)
        result = await flow.async_step_manual_upload()
        assert result["type"] == "form"
        assert result["step_id"] == "manual_upload"

        # Step 2: Submit file upload (with file ID from FileSelector)
        flow._gateway = {"host": "192.168.1.3"}
        with patch("custom_components.luxor_living.config_flow.shutil.copy"):
            with patch("pathlib.Path.exists", return_value=True):
                with patch("pathlib.Path.is_file", return_value=True):
                    result = await flow.async_step_manual_upload(
                        {CONF_LXP_FILE: "019b336bd0ef4a4b4b3318d08a60e437"}
                    )

        # manual_upload creates the entry directly with the captured gateway.
        assert result["type"] == "create_entry"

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
