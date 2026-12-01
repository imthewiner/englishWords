"""硬门回归用例：证据锚定口径改动不得把这四个词判错。

期望：
  abandonment  无库内词根            → 不可发布（anchor_ok=0）
  manhunt      词根 man(manus)       → 不可发布（etymon manus 不在原文）
  monument     词根 mono 被切成 mon  → 不可发布（etymon μόνος 不在原文）
  abnormal     词根 norma(norma)     → 可发布（表面与 etymon 都在原文）

用法：python scripts/test_anchor_gate.py
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import evidence_gate  # noqa: E402

DB = os.path.join(ROOT, "data", "db", "etymology.db")
CASES = {"abandonment": False, "manhunt": False, "monument": False, "abnormal": True}


def main() -> int:
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    ok = 0
    rows = []
    for word, expect in CASES.items():
        rec = con.execute(
            "select id,word,root_id,coalesce(etymology_en,'') en,coalesce(morphemes_json,'[]') mj,"
            " coalesce(anchor_ok,0) aok from research where word=?",
            (word,),
        ).fetchone()
        if not rec:
            rows.append({"word": word, "result": "MISSING", "expect": expect})
            continue
        parts = json.loads(rec["mj"])
        roots = [p["id"] for p in parts if p.get("id")]
        computed, why = evidence_gate.anchor_for_entry(con, rec["root_id"], rec["en"]) if rec["root_id"] else (False, "无根")
        publishable = bool(rec["root_id"]) and computed
        passed = publishable == expect
        ok += 1 if passed else 0
        rows.append(
            {
                "word": word,
                "expect_publishable": expect,
                "root": rec["root_id"],
                "parts": " + ".join("%s[%s]" % (p["surface"], p.get("id")) for p in parts),
                "anchor_ok_db": rec["aok"],
                "anchor_computed": computed,
                "why": why,
                "result": "PASS" if passed else "FAIL",
            }
        )
    print(json.dumps({"cases": len(CASES), "pass": ok, "detail": rows}, ensure_ascii=False, indent=2))
    con.close()
    return 0 if ok == len(CASES) else 1


if __name__ == "__main__":
    raise SystemExit(main())
