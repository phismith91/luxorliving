"""Regression tests for the open points of the 2026-12-16 source audit."""

import asyncio
import os
import subprocess
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import aiohttp
import pytest
import yaml
from homeassistant.exceptions import Unauthorized

from custom_components.luxor_living.config_flow import LuxorLivingConfigFlow
from custom_components.luxor_living.diagnostics import async_get_config_entry_diagnostics
from custom_components.luxor_living.health_view import LuxorLivingHealthView
from custom_components.luxor_living.push_client import PushClient, redact_url
from custom_components.luxor_living.rest_client import AuthenticationError, BAOSRestClient


async def test_health_needs_admin():
    """Entry ids and traffic are not for every Home Assistant user."""
    request = MagicMock()
    request.__getitem__.return_value = MagicMock(is_admin=False)
    with pytest.raises(Unauthorized):
        await LuxorLivingHealthView(MagicMock()).get(request)


@pytest.mark.parametrize("consent", [True, False])
async def test_diagnostics_redact_push_url(consent):
    """The forwarder URL may carry a token."""
    entry = MagicMock(
        data={}, options={"allow_diagnostics": consent, "push_ws_url": "wss://u:secret@h/x"}
    )
    entry.runtime_data = None
    hass = MagicMock(data={})
    result = await async_get_config_entry_diagnostics(hass, entry)
    assert "secret" not in str(result)


async def test_push_client_does_not_log_url_credentials(caplog):
    """User info and query of the URL stay out of the log."""
    client = PushClient(MagicMock(), "e", "wss://u:secret@host:8/path?token=secret2")
    session = MagicMock()

    def connect(*args, **kwargs):
        client._stopped = True
        raise RuntimeError("boom")

    session.ws_connect = connect
    with (
        patch(
            "custom_components.luxor_living.push_client.async_get_clientsession",
            return_value=session,
        ),
        patch("asyncio.sleep", new=AsyncMock()),
        caplog.at_level("DEBUG"),
    ):
        await client._run()

    assert "host:8/path" in caplog.text
    assert "secret" not in caplog.text


async def test_push_client_waits_after_clean_close():
    """A server that closes right away must not cause a busy reconnect loop."""
    client = PushClient(MagicMock(), "e", "ws://host")
    events = []

    class Socket:
        async def __aenter__(self):
            events.append("connect")
            if events.count("connect") == 2:
                client._stopped = True
            return MagicMock()

        async def __aexit__(self, *args):
            return False

    session = MagicMock()
    session.ws_connect = lambda *a, **k: Socket()

    async def sleep(seconds):
        events.append("sleep")

    with (
        patch(
            "custom_components.luxor_living.push_client.async_get_clientsession",
            return_value=session,
        ),
        patch.object(client, "_listen", new=AsyncMock()),
        patch("asyncio.sleep", new=sleep),
    ):
        await client._run()

    assert events[:3] == ["connect", "sleep", "connect"]


async def test_network_error_at_login_is_not_a_wrong_password():
    """The config flow has to tell the two apart."""
    session = MagicMock()
    session.post.side_effect = aiohttp.ClientError("unreachable")
    with pytest.raises(ConnectionError) as err:
        await BAOSRestClient("h", session=session).login("u", "p")
    # Still an AuthenticationError for the reconnect paths in the gateway
    assert isinstance(err.value, AuthenticationError)


@pytest.mark.parametrize("step", ["gateway", "reauth"])
async def test_config_flow_reports_cannot_connect(step):
    from custom_components.luxor_living.rest_client import LoginUnreachableError

    flow = LuxorLivingConfigFlow()
    flow.hass = MagicMock()
    form = {"host": "h", "username": "u", "password": "p", "connection_type": "tunneling"}
    with (
        patch.object(flow, "_validate_credentials", side_effect=LoginUnreachableError("x")),
        patch.object(flow, "_get_reauth_entry", return_value=MagicMock(data={"host": "h"})),
    ):
        if step == "gateway":
            result = await flow.async_step_gateway(form)
        else:
            result = await flow.async_step_reauth_confirm(form)
    assert result["errors"]["base"] == "cannot_connect"


# async_step_user is the gateway/download entry point now; the upload steps are
# async_step_manual_upload (new setups) and async_step_reconfigure (existing).
@pytest.mark.parametrize("step", ["async_step_manual_upload", "async_step_reconfigure"])
async def test_config_flow_handles_rejected_upload(step):
    """process_uploaded_file raises ValueError for an unknown upload id."""
    flow = LuxorLivingConfigFlow()
    flow.hass = MagicMock()
    flow.hass.async_add_executor_job = AsyncMock(side_effect=ValueError("File does not exist"))
    result = await getattr(flow, step)({"lxp_file": "gone"})
    assert result["errors"]["base"] == "file_not_found"


def test_redact_url_hides_unparsable_url():
    # The full-width slash makes urlsplit raise a ValueError that repeats the netloc
    assert "secret" not in redact_url("wss://u:secret@host／.invalid/ws")


@pytest.mark.parametrize("step", ["async_step_manual_upload", "async_step_reconfigure"])
async def test_config_flow_handles_unreadable_file(step):
    flow = LuxorLivingConfigFlow()
    flow.hass = MagicMock()
    flow.hass.async_add_executor_job = AsyncMock(return_value="/tmp/x.lxp")
    with patch.object(flow, "_validate_lxp_file", side_effect=PermissionError):
        result = await getattr(flow, step)({"lxp_file": "upload"})
    assert result["errors"]["base"] == "file_not_found"


@pytest.mark.parametrize(
    ("tag", "ok"),
    [("v1.3.0", True), ("v1.3.0-rc.1", True), ("v1.3.0-$(id)", False), ('v1.3.0";id;"', False)],
)
def test_release_rejects_tags_with_shell_syntax(tmp_path, tag, ok):
    workflow = yaml.safe_load(Path(".github/workflows/release.yml").read_text())
    steps = workflow["jobs"]["release"]["steps"]
    script = next(step["run"] for step in steps if step.get("id") == "meta")
    output = tmp_path / "out"
    env = {"RAW_TAG": tag, "GITHUB_OUTPUT": str(output), "PATH": os.environ["PATH"]}
    result = subprocess.run(["bash", "-e", "-c", script], env=env, capture_output=True)
    assert (result.returncode == 0) is ok
    assert output.exists() is ok


@pytest.mark.parametrize(
    "url",
    [
        "wss:///u:secret@host/ws",  # no authority, so all of it is path
        "u:secret@host/ws",
        "wss://u:secret/x@host/ws",  # unencoded / ? # cut the authority inside the password
        "wss://u:secret?x@host/ws",
        "wss://u:secret#x@host/ws",
    ],
)
def test_redact_url_hides_misplaced_credentials(url):
    assert "secret" not in redact_url(url)
