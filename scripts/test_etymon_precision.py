"""etymon 精度回归（函数级，按维护者 2026-12-01 精确规格）。

必须过：abrogō vs abrogare / portāre vs portare
必须拒：terra vs terrour / manus vs humanus / μόνος vs kimono 原文 / fōrma vs formīca / venīre vs venēnum

用法：python scripts/test_etymon_precision.py
"""
from __future__ import annotations

import json
import os
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import evidence_gate  # noqa: E402

CASES = [
    ("abrogō", "from Latin abrogare, present active infinitive of abrogō", True),
    ("portāre", "Borrowed from Latin portare, present active infinitive of portō", True),
    ("terra", "From Old French terrour, from Latin terror", False),
    ("manus", "From Latin homō, humanus, from Proto-Italic", False),
    ("μόνος (mónos)", "Borrowed from Japanese 着物 (kimono)", False),
    ("fōrma", "From Latin formīca (ant), a derivation of the same root", False),
    ("venīre", "From Old French venim, venēnum (poison)", False),
]


def main() -> int:
    rows, ok = [], 0
    for et, text, expect in CASES:
        got = evidence_gate.etymon_present(et, text)
        passed = got == expect
        ok += 1 if passed else 0
        rows.append({"etymon": et, "got": got, "expect": expect, "result": "PASS" if passed else "FAIL"})
    print(json.dumps({"cases": len(CASES), "pass": ok, "detail": rows}, ensure_ascii=False, indent=2))
    return 0 if ok == len(CASES) else 1


if __name__ == "__main__":
    raise SystemExit(main())
