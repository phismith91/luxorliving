import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GATE = ROOT / "scripts" / "mutation_gate.py"

LINES = """\
    custom_components.luxor_living.lxp_parser.xǁLXPParserǁparse__mutmut_1: killed
    custom_components.luxor_living.lxp_parser.xǁLXPParserǁparse__mutmut_2: survived
    custom_components.luxor_living.lxp_parser.xǁLXPParserǁparse__mutmut_3: timeout
    custom_components.luxor_living.entity_mapper.xǁEntityMapperǁmap_all__mutmut_1: killed
"""


def _run(stdin: str):
    return subprocess.run(
        [sys.executable, str(GATE)], input=stdin, capture_output=True, text=True, check=False
    )


def test_gate_counts_killed_and_timeout_per_module():
    out = _run(LINES).stdout
    assert "lxp_parser: 66.7 % (2/3)" in out
    assert "entity_mapper: 100.0 % (1/1)" in out


def test_gate_passes_above_floor_and_fails_below_it_or_without_mutants():
    floors = json.loads((ROOT / "docs" / "mutation-baseline.json").read_text(encoding="utf-8"))
    assert set(floors) == {"lxp_parser", "entity_mapper"}
    assert _run(LINES).returncode == 0
    all_survived = LINES.replace("killed", "survived").replace("timeout", "survived")
    assert _run(all_survived).returncode == 1
    assert _run("").returncode == 1
