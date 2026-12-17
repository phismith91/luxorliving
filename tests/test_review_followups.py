"""Follow-ups from the 1.3.0 review: push settings order, health timestamp, warning text."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest

from custom_components.luxor_living.health_view import LuxorLivingHealthView
from custom_components.luxor_living.override_handler import OverrideHandler
from tests.test_push_view import _make_request, _make_view

PAYLOAD = {"entry_id": "test_entry", "address": "1/2/3", "value": True}


@pytest.mark.asyncio
async def test_push_view_prefers_options_over_data_like_the_form():
    """The options form shows options first, so a saved token there must win."""
    view, _entry, _gw = _make_view(
        entry_data={"push_token": "old", "push_auth_method": "token"},
        entry_options={"push_token": "new", "push_auth_method": "token"},
    )
    new = await view.post(_make_request(PAYLOAD, {"X-LUXOR-PUSH-TOKEN": "new"}))
    old = await view.post(_make_request(PAYLOAD, {"X-LUXOR-PUSH-TOKEN": "old"}))
    assert new.status == 200
    assert old.status == 403


@pytest.mark.asyncio
async def test_push_view_options_method_wins_over_data_method():
    view, _entry, _gw = _make_view(
        entry_data={"push_token": "t", "push_auth_method": "none"},
        entry_options={"push_auth_method": "token"},
    )
    resp = await view.post(_make_request(PAYLOAD, {"X-LUXOR-PUSH-TOKEN": "wrong"}))
    assert resp.status == 403


@pytest.mark.asyncio
async def test_health_timestamp_is_wall_clock_iso():
    hass = MagicMock()
    hass.config_entries.async_entries.return_value = []
    view = LuxorLivingHealthView(hass)
    before = datetime.now(timezone.utc)
    body = json.loads((await view.get(MagicMock())).body.decode())
    stamp = datetime.fromisoformat(body["timestamp"])
    assert before <= stamp <= datetime.now(timezone.utc)


def test_unmatched_override_warning_says_only_light_and_switch(caplog):
    handler = OverrideHandler({"actuators": [{"address": "1/1/1", "platform": "switch"}]})
    with caplog.at_level(logging.WARNING):
        handler.log_unmatched_actuator_overrides()
    assert "light or switch" in caplog.text
