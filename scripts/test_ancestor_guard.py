"""祖先守卫 + 残留阈值回归（维护者 2026-12-01 定的 5 例）。

必须：abandon / abnormally 拒；abnormal / teleport / adduction 过。
用法：python scripts/test_ancestor_guard.py
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import evidence_gate  # noqa: E402
import research  # noqa: E402

DB = os.path.join(ROOT, "data", "db", "etymology.db")
CASES = {
    "abandon": False,        # 整词祖先 bandon
    "abnormally": True,      # ab + norm + ally（补 norm 后）
    "abnormal": True,        # ab + norm + al
    "abstemiousness": False,  # 残留 10 个字母
    "teleport": True,
    "adduction": True,
}


def main() -> int:
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    rows, ok = [], 0
    for word, expect in CASES.items():
        rec = con.execute(
            "select word,root_id,coalesce(anchor_ok,0) aok,coalesce(etymology_en,'') en,coalesce(morphemes_json,'[]') mj from research where word=?",
            (word,),
        ).fetchone()
        if not rec:
            rows.append({"word": word, "result": "MISSING"})
            continue
        parts = json.loads(rec["mj"])
        ok_res, why_res = research.residue_ok(parts, word)
        is_anc, why_anc = evidence_gate.ancestor_guard(con, rec["root_id"], rec["en"], parts) if rec["root_id"] else (True, "无根")
        publishable = bool(rec["root_id"]) and bool(rec["aok"]) and ok_res and not is_anc
        passed = publishable == expect
        ok += 1 if passed else 0
        rows.append(
            {
                "word": word,
                "seg": " + ".join("%s[%s]" % (p["surface"], p.get("id")) for p in parts),
                "anchor_ok": rec["aok"],
                "residue_ok": ok_res,
                "residue_why": why_res,
                "ancestor": is_anc,
                "ancestor_why": why_anc,
                "publishable": publishable,
                "expect": expect,
                "result": "PASS" if passed else "FAIL",
            }
        )
    con.close()
    print(json.dumps({"cases": len(CASES), "pass": ok, "detail": rows}, ensure_ascii=False, indent=2))
    return 0 if ok == len(CASES) else 1


if __name__ == "__main__":
    raise SystemExit(main())
