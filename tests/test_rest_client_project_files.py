"""Tests for the project-file API on BAOSRestClient.

Covers ``GET /rest/project`` (listing) and ``GET /rest/project/<name>``
(download), verified against firmware IP1-1.3.8 — see docs/BAOS_ENDPOINTS.md.

The fake server mirrors the real gateway in two ways that matter:

- both endpoints answer **403** without a valid session cookie, not 401;
- the download is only served for names that appear in the listing.

It also proves the client sends the cookie, because a client that forgot it
would get 403 and the tests would fail.
"""

from __future__ import annotations

import pytest

pytest.importorskip("aiohttp")

from aiohttp import web  # noqa: E402
from aiohttp.test_utils import TestClient, TestServer  # noqa: E402

from custom_components.luxor_living.rest_client import (  # noqa: E402
    AuthenticationError,
    BAOSRestClient,
    ProjectFileError,
    ProjectFileUnsupportedError,
)

# The fake gateway runs on a local socket. pytest-homeassistant-custom-component
# blocks sockets by default, so this module opts in explicitly, matching the
# repo convention (see pyproject markers).
pytestmark = pytest.mark.enable_socket

TOKEN = "test_token_0123456789abcdef"

# A minimal but valid LXP, in the LUXORplug namespace.
LXP_BYTES = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    '<project xmlns="http://www.theben.de/LUXORplug/2016/12" name="Test Project">'
    '<adapter name="LUXORliving IP1" address="192.168.1.167:3671"/>'
    "<devices/>"
    "</project>"
).encode()

FILES = [
    {"name": "luxorProject.lxp", "size": len(LXP_BYTES), "last_mod": "2026-12-13 22:20:36"},
    {"name": "dpconfig.json", "size": 210055, "last_mod": "2026-12-13 22:20:37"},
    {"name": "backup one.lxu", "size": 27030, "last_mod": "2024-08-23 23:14:45"},
]


def _authorised(request: web.Request) -> bool:
    """True when the request carries the session cookie the gateway expects."""
    cookie = request.headers.get("Cookie", "")
    # The client sends user=%22TOKEN%22 (URL-encoded double quotes).
    return TOKEN in cookie


async def _login(request: web.Request) -> web.Response:
    return web.Response(text=TOKEN)


async def _logout(request: web.Request) -> web.Response:
    return web.Response(status=204)


async def _list_project(request: web.Request) -> web.Response:
    if not _authorised(request):
        return web.Response(status=403)
    return web.json_response(
        {"files": FILES, "space": {"maximum": 20971520, "usage": 3.7, "used": 785869}}
    )


async def _download_project(request: web.Request) -> web.Response:
    if not _authorised(request):
        return web.Response(status=403)
    name = request.match_info["name"]
    if name not in {f["name"] for f in FILES}:
        return web.Response(status=404)
    if name == "luxorProject.lxp":
        return web.Response(body=LXP_BYTES, content_type="application/octet-stream")
    return web.Response(body=b"other-bytes", content_type="application/octet-stream")


async def _device(request: web.Request) -> web.Response:
    if not _authorised(request):
        return web.Response(status=403)
    return web.json_response({"device": {"build_version": "IP1-1.3.8", "name": "LUXORliving IP1"}})


@pytest.fixture
def app() -> web.Application:
    """Fake gateway with the endpoints verified on IP1-1.3.8."""
    application = web.Application()
    application.router.add_post("/rest/login", _login)
    application.router.add_post("/rest/logout", _logout)
    application.router.add_get("/rest/project", _list_project)
    application.router.add_get("/rest/project/{name}", _download_project)
    application.router.add_get("/rest/device", _device)
    return application


async def _client(tc: TestClient, *, login: bool = True) -> BAOSRestClient:
    """Build a client wired to the test server's session.

    ``tc.server.port`` is typed as ``int | None``; it is always set once the
    server has started, so narrow it explicitly rather than sprinkling ignores.
    """
    port = tc.server.port
    assert port is not None
    client = BAOSRestClient(tc.server.host, port=port, use_https=False)
    client._session = tc.session
    if login:
        await client.login("admin", "admin")
    return client


@pytest.mark.asyncio
@pytest.mark.integration
async def test_list_project_files(app):
    async with TestClient(TestServer(app)) as tc:
        await tc.start_server()
        client = await _client(tc)
        files = await client.list_project_files()

    assert [f["name"] for f in files] == [f["name"] for f in FILES]
    assert files[0]["size"] == len(LXP_BYTES)


@pytest.mark.asyncio
@pytest.mark.integration
async def test_fetch_project_file_returns_bytes(app):
    async with TestClient(TestServer(app)) as tc:
        await tc.start_server()
        client = await _client(tc)
        data = await client.fetch_project_file("luxorProject.lxp")

    assert data == LXP_BYTES
    assert data.startswith(b"<?xml")
    assert b"LUXORplug/2016/12" in data


@pytest.mark.asyncio
@pytest.mark.integration
async def test_fetch_project_file_url_encodes_the_name(app):
    """A name with a space must be encoded, not sent raw."""
    async with TestClient(TestServer(app)) as tc:
        await tc.start_server()
        client = await _client(tc)
        # "backup one.lxu" only resolves if the client encodes the space.
        data = await client.fetch_project_file("backup one.lxu")

    assert data == b"other-bytes"


@pytest.mark.asyncio
@pytest.mark.integration
async def test_fetch_unknown_file_raises_unsupported(app):
    """404 on a known-but-absent file is reported as unsupported, not a crash."""
    async with TestClient(TestServer(app)) as tc:
        await tc.start_server()
        client = await _client(tc)
        with pytest.raises(ProjectFileUnsupportedError):
            await client.fetch_project_file("nope.lxp")


@pytest.mark.asyncio
async def test_fetch_project_file_requires_login():
    """An unauthenticated client must not even attempt the request."""
    client = BAOSRestClient("192.0.2.1")
    with pytest.raises(AuthenticationError, match="Not logged in"):
        await client.fetch_project_file("luxorProject.lxp")


@pytest.mark.asyncio
async def test_list_project_files_requires_login():
    client = BAOSRestClient("192.0.2.1")
    with pytest.raises(AuthenticationError, match="Not logged in"):
        await client.list_project_files()


@pytest.mark.asyncio
async def test_fetch_project_file_rejects_empty_name():
    client = BAOSRestClient("192.0.2.1")
    client.session_token = "tok"
    with pytest.raises(ProjectFileError, match="No filename"):
        await client.fetch_project_file("")


@pytest.mark.asyncio
@pytest.mark.integration
async def test_get_device_info(app):
    async with TestClient(TestServer(app)) as tc:
        await tc.start_server()
        client = await _client(tc)
        info = await client.get_device_info()

    assert info["build_version"] == "IP1-1.3.8"
    assert info["name"] == "LUXORliving IP1"


@pytest.mark.asyncio
async def test_list_project_files_404_is_unsupported():
    """A gateway without the endpoint (404) maps to ProjectFileUnsupportedError."""
    application = web.Application()

    async def not_found(request: web.Request) -> web.Response:
        return web.Response(status=404)

    application.router.add_get("/rest/project", not_found)

    async with TestClient(TestServer(application)) as tc:
        await tc.start_server()
        client = await _client(tc, login=False)
        client.session_token = "tok"
        with pytest.raises(ProjectFileUnsupportedError):
            await client.list_project_files()


@pytest.mark.asyncio
async def test_list_project_files_bad_shape_raises():
    """A 200 response without a 'files' list is an error, not an empty list."""
    application = web.Application()

    async def no_files(request: web.Request) -> web.Response:
        return web.json_response({"space": {}})

    application.router.add_get("/rest/project", no_files)

    async with TestClient(TestServer(application)) as tc:
        await tc.start_server()
        client = await _client(tc, login=False)
        client.session_token = "tok"
        with pytest.raises(ProjectFileError, match="no 'files' list"):
            await client.list_project_files()


@pytest.mark.asyncio
async def test_fetch_empty_body_raises():
    """A 200 with an empty body is a failure, not an empty file."""
    application = web.Application()

    async def empty(request: web.Request) -> web.Response:
        return web.Response(body=b"", content_type="application/octet-stream")

    application.router.add_get("/rest/project/{name}", empty)

    async with TestClient(TestServer(application)) as tc:
        await tc.start_server()
        client = await _client(tc, login=False)
        client.session_token = "tok"
        with pytest.raises(ProjectFileError, match="empty file"):
            await client.fetch_project_file("x.lxp")
