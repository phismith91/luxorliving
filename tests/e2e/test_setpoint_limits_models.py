"""Only heating actuators whose parameter tables were checked get decoded limits (#282)."""

from pathlib import Path

import pytest
from homeassistant.const import Platform

from custom_components.luxor_living.entity_mapper import EntityMapper
from custom_components.luxor_living.lxp_parser import LXPParser

from .lxp_builder import build_lxp

ROLES = ["Istwert", "Sollwert", "StatusSollwert"]


async def _climate(tmp_path: Path, app_id: str):
    xml = build_lxp(
        name="Test Device",
        app_id=app_id,
        kind="actuator",
        affected="1",
        roles=ROLES,
        parameters={"heizungsart": "230", "minSollwert": "1", "maxSollwert": "15"},
    )
    path = tmp_path / "p.lxp"
    path.write_text(xml, encoding="utf-8")
    mapper = EntityMapper(await LXPParser(path).parse())
    return [e for e in mapper.entities if e.platform == Platform.CLIMATE][0]


@pytest.mark.parametrize("app_id", ["18497", "18498", "18499", "18502"])
async def test_verified_models_are_flagged(tmp_path, app_id):
    """H6 24V, E1, E1 S RF and H6."""
    entity = await _climate(tmp_path, app_id)
    assert entity.attributes["setpoint_limits_verified"] is True


@pytest.mark.parametrize("app_id", ["99999", ""])
async def test_other_models_are_not_flagged(tmp_path, app_id):
    entity = await _climate(tmp_path, app_id)
    assert entity.attributes["setpoint_limits_verified"] is False
