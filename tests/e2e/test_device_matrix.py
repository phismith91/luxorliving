"""End-to-end: LXP file -> parser (default import) -> mapper -> entities.

One row per device channel shape found in real exports (`device_shapes.json`, structure
only). `expected_entities.json` pins what the integration produces today (golden master).
A diff means behaviour changed: check it, then regenerate with `UPDATE_GOLDEN=1 pytest
tests/e2e/test_device_matrix.py`. Rows marked in `KNOWN_BUGS` are expected to differ from
the golden file until fixed.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from custom_components.luxor_living.entity_mapper import EntityMapper
from custom_components.luxor_living.lxp_parser import LXPParser

from .lxp_builder import build_lxp

HERE = Path(__file__).parent
SHAPES = json.loads((HERE / "device_shapes.json").read_text(encoding="utf-8"))
GOLDEN_FILE = HERE / "expected_entities.json"
GOLDEN: dict[str, list[str]] = (
    json.loads(GOLDEN_FILE.read_text(encoding="utf-8")) if GOLDEN_FILE.exists() else {}
)
M140_APP_ID = "18585"
UPDATE = os.environ.get("UPDATE_GOLDEN") == "1"


def _rows():
    for dev in SHAPES:
        if dev["app_id"] == M140_APP_ID:
            continue  # covered by test_m140_channels_become_entities
        for i, shape in enumerate(dev["shapes"]):
            yield pytest.param(dev, shape, f"{dev['app_id']}-{i}", id=f"{dev['product']}#{i}")


async def _entities(tmp_path: Path, dev: dict, shape: dict) -> list[str]:
    xml = build_lxp(
        name=f"{dev['product']} Test",
        app_id=dev["app_id"],
        kind=shape["kind"],
        affected=shape["affected"],
        roles=shape["roles"],
        sensor_type=shape["sensor_type"],
        parameters=shape["parameters"],
    )
    path = tmp_path / "p.lxp"
    path.write_text(xml, encoding="utf-8")
    project = await LXPParser(path).parse()
    mapper = EntityMapper(project)
    return sorted(
        (
            f"{e.platform.value}:{e.entity_type}|{e.name}|{e.device_name}|"
            f"{json.dumps(e.datapoints, sort_keys=True)}|"
            f"{json.dumps(e.attributes, sort_keys=True, default=str)}"
        )
        for e in mapper.entities
        if e.entity_type != "health"
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("dev,shape,key", list(_rows()))
async def test_device_shape_maps_to_golden_entities(tmp_path, dev, shape, key):
    actual = await _entities(tmp_path, dev, shape)
    if UPDATE:
        GOLDEN[key] = actual
        GOLDEN_FILE.write_text(json.dumps(GOLDEN, indent=1, sort_keys=True), encoding="utf-8")
        return
    assert key in GOLDEN, "no golden entry; run with UPDATE_GOLDEN=1 and review the diff"
    assert actual == GOLDEN[key]


@pytest.mark.xfail(strict=True, reason="#258: M140 channels are dropped; fixed by PR #260")
@pytest.mark.asyncio
@pytest.mark.parametrize(
    "shape",
    [
        s
        for d in SHAPES
        if d["app_id"] == M140_APP_ID
        for s in d["shapes"]
        if "Windgeschwindigkeit" in s["roles"]
    ],
)
async def test_m140_channels_become_entities(tmp_path, shape):
    """M140 channels with the weather roles must produce entities (default import)."""
    dev = next(d for d in SHAPES if d["app_id"] == M140_APP_ID)
    assert await _entities(tmp_path, dev, shape), "weather station channel produced no entity"


@pytest.mark.asyncio
@pytest.mark.parametrize("channel", ["", "abc", "1.5"])
async def test_malformed_channel_number_does_not_abort_import(tmp_path, channel):
    """Found by the fuzz test: int(channel) used to raise and kill the whole import."""
    xml = build_lxp(
        name="S4 Test", app_id="18468", kind="actuator", affected="1", roles=["OnOff"]
    ).replace('channel="1"', f'channel="{channel}"')
    path = tmp_path / "p.lxp"
    path.write_text(xml, encoding="utf-8")
    project = await LXPParser(path).parse()
    assert [
        e.platform.value for e in EntityMapper(project).entities if e.entity_type != "health"
    ] == ["light"]
