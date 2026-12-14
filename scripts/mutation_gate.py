#!/usr/bin/env python3
"""Fail if the mutation score of a gated module dropped below docs/mutation-baseline.json.

Input: the output of `mutmut results --all true` on stdin, lines like
`custom_components.luxor_living.lxp_parser.xǁLXPParserǁparse__mutmut_3: survived`.
Score = (killed + timeout) / all mutants of the module. Raise the baseline on purpose,
in the same commit that adds the tests.
"""

from __future__ import annotations

import json
import re
import sys
from collections import Counter
from pathlib import Path

BASELINE = Path(__file__).resolve().parent.parent / "docs" / "mutation-baseline.json"
TOLERANCE = 0.5  # percentage points, absorbs flaky timeouts


def scores(lines: list[str]) -> dict[str, tuple[int, int]]:
    """Return {module: (killed_or_timeout, total)} from mutmut result lines."""
    good: Counter[str] = Counter()
    total: Counter[str] = Counter()
    for line in lines:
        m = re.match(r"\s*custom_components\.luxor_living\.(\w+)\..*?:\s*(\w[\w ]*)$", line)
        if not m:
            continue
        module, status = m.group(1), m.group(2).strip()
        total[module] += 1
        if status in ("killed", "timeout"):
            good[module] += 1
    return {mod: (good[mod], total[mod]) for mod in total}


def main() -> int:
    baseline: dict[str, float] = json.loads(BASELINE.read_text(encoding="utf-8"))
    found = scores(sys.stdin.read().splitlines())
    failed = False
    for module, floor in baseline.items():
        good, total = found.get(module, (0, 0))
        if not total:
            print(f"FAIL {module}: no mutants found")
            failed = True
            continue
        score = 100 * good / total
        ok = score >= floor - TOLERANCE
        print(
            f"{'ok  ' if ok else 'FAIL'} {module}: {score:.1f} % ({good}/{total}), floor {floor} %"
        )
        failed |= not ok
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
