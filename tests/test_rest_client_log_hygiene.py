"""Response header values (cookies, tokens) must never reach the debug log."""

import logging
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.luxor_living.rest_client import BAOSRestClient

SECRET = "s3cr3t-session-value"


@pytest.mark.asyncio
async def test_login_debug_log_has_header_names_but_no_values(caplog):
    response = MagicMock(status=200, headers={"Set-Cookie": f"sid={SECRET}"})
    response.text = AsyncMock(return_value="token123")
    post = MagicMock()
    post.return_value.__aenter__ = AsyncMock(return_value=response)
    post.return_value.__aexit__ = AsyncMock(return_value=False)
    session = MagicMock(post=post)

    client = BAOSRestClient("127.0.0.1", session=session)
    caplog.set_level(logging.DEBUG, logger="custom_components.luxor_living.rest_client")
    await client.login("admin", "admin")

    assert SECRET not in caplog.text
    assert "Set-Cookie" in caplog.text


@pytest.mark.asyncio
async def test_tunneling_debug_log_has_header_names_but_no_values(caplog):
    response = MagicMock(status=204, headers={"Set-Cookie": f"sid={SECRET}"})
    put = MagicMock()
    put.return_value.__aenter__ = AsyncMock(return_value=response)
    put.return_value.__aexit__ = AsyncMock(return_value=False)

    client = BAOSRestClient("127.0.0.1", session=MagicMock(put=put))
    client.session_token = "token123"
    caplog.set_level(logging.DEBUG, logger="custom_components.luxor_living.rest_client")
    await client.enable_tunneling()

    assert SECRET not in caplog.text
    assert "Set-Cookie" in caplog.text
