"""Property-based fuzz of the LXP import (file -> parser -> mapper).

Generates valid XML whose attributes are randomly missing, empty, non-numeric or
duplicated, with real and invented roles. The import must never raise, and the
entities it returns must obey a few basic rules.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from xml.sax.saxutils import quoteattr

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from custom_components.luxor_living.entity_mapper import EntityMapper
from custom_components.luxor_living.lxp_parser import LXPParser

NS = "http://www.theben.de/LUXORplug/2016/12"

ROLES = [
    "OnOff", "StatusOnOff", "Dimmen%", "UpDown", "StepStop", "Höhe%", "Lamelle%",
    "Istwert", "Sollwert", "StatusSollwert", "status@Sollwert", "Temperatur",
    "Windgeschwindigkeit", "Regen", "HelligkeitLinks", "MasterSlave", "Scene",
    "ZentralAus", "Panik", "WindowContact", "UmschaltenHeitzenKühlen",
]  # fmt: skip
APP_IDS = ["18585", "18502", "18577", "18473", "18516", "18546", "1027", "", "99999"]

# text without XML control characters; umlauts and empty strings on purpose
text = st.text(
    alphabet=st.characters(
        blacklist_categories=("Cs", "Cc"), blacklist_characters="\x00\ufffe\uffff"
    ),
    max_size=12,
)
maybe = st.one_of(st.none(), text)  # None = attribute missing
address = st.one_of(st.none(), st.integers(0, 70000).map(str), text)
role = st.one_of(st.sampled_from(ROLES), text)


@st.composite
def datapoint(draw):
    return {"address": draw(address), "role": draw(st.one_of(st.none(), role))}


@st.composite
def channel(draw):
    return {
        "kind": draw(st.sampled_from(["sensor", "actuator"])),
        "name": draw(maybe),
        "channel": draw(st.one_of(st.none(), st.integers(0, 20).map(str), text)),
        "affected": draw(st.one_of(st.none(), st.sampled_from(["0", "1"]), text)),
        "sensorType": draw(st.one_of(st.none(), st.sampled_from(["0", "1"]), text)),
        "params": draw(
            st.dictionaries(st.sampled_from(["activateRTR", "heizungsart"]), text, max_size=2)
        ),
        "datapoints": draw(st.lists(datapoint(), max_size=6)),
    }


@st.composite
def device(draw):
    return {
        "name": draw(maybe),
        "appId": draw(st.one_of(st.none(), st.sampled_from(APP_IDS), text)),
        "id": draw(st.one_of(st.none(), st.sampled_from(["d1", "d2", "d3"]))),  # collisions
        "channels": draw(st.lists(channel(), max_size=5)),
    }


def _attrs(pairs: dict) -> str:
    return " ".join(f"{k}={quoteattr(v)}" for k, v in pairs.items() if v is not None)


def to_xml(devices: list[dict]) -> str:
    out = [f'<?xml version="1.0" encoding="UTF-8"?><project xmlns="{NS}" name="Fuzz"><devices>']
    for d in devices:
        out.append(f"<device {_attrs({'name': d['name'], 'appId': d['appId'], 'id': d['id']})}>")
        for c in d["channels"]:
            head = _attrs(
                {k: c[k] for k in ("name", "channel", "affected", "sensorType")}
                if c["kind"] == "sensor"
                else {k: c[k] for k in ("name", "channel", "affected")}
            )
            out.append(f"<{c['kind']} {head}>")
            for k, v in c["params"].items():
                out.append(f"<parameter {_attrs({'name': k, 'value': v})}/>")
            for dp in c["datapoints"]:
                out.append(f"<datapoint {_attrs(dp)}/>")
            out.append(f"</{c['kind']}>")
        out.append("</device>")
    out.append("</devices></project>")
    return "".join(out)


# mutmut runs this test once per mutant: keep it short there (it sets MUTANT_UNDER_TEST)
MAX_EXAMPLES = 30 if os.environ.get("MUTANT_UNDER_TEST") else 300


@settings(
    max_examples=MAX_EXAMPLES,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow, HealthCheck.function_scoped_fixture],
)
@given(st.lists(device(), max_size=4))
def test_import_never_raises_and_entities_are_sane(devices):
    import asyncio

    xml = to_xml(devices)
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "fuzz.lxp"
        path.write_text(xml, encoding="utf-8")
        project = asyncio.run(LXPParser(path).parse())
    entities = EntityMapper(project).entities
    # unique_id is only unique per platform (an OnOff light and binary sensor may share one)
    ids = [(e.platform, e.unique_id) for e in entities]
    assert len(ids) == len(set(ids)), f"duplicate unique_ids: {ids}"
    for e in entities:
        assert e.unique_id, "empty unique_id"
        assert e.platform is not None
        assert isinstance(e.name, str)
