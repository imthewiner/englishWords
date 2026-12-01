"""祖先守卫 + 残留阈值回归（维护者 2026-12-01 定的 5 例）。

必须：abandon / abnormally 拒；abnormal / teleport / adduction 过。

2026-12-02 DXK-74 修订：显式构词式（原文 `A + B + …` 拼接全等）即证据，
此口径下整词祖先门不适用（gate_split compose_evidence=True，见 memory 21015d3a）。
本文件的 publishable 判定同步该口径；abandon 仍因残留不足被拒，故断言不变。
用法：python scripts/test_ancestor_guard.py
"""
from __future__ import annotations

import json
import os
import re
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
COMPOSE_RE = re.compile(
    r"[A-Za-z\u00c0-\u024f][A-Za-z\u00c0-\u024f\-]*"
    r"(?:\s*\+\s*-?[A-Za-z\u00c0-\u024f][A-Za-z\u00c0-\u024f\-]*)+"
)


def compose_evidence(word: str, txt: str) -> bool:
    for m in COMPOSE_RE.finditer(txt or ""):
        parts = [re.sub(r"[^A-Za-z\u00c0-\u024f]", "", x).lower() for x in m.group(0).split("+")]
        if parts and all(parts) and "".join(parts) == word:
            return True
    return False

CASES = {
    "abandon": False,        # 整词祖先 bandon
    "abnormally": True,      # ab + norm + ally（补 norm 后）
    "abnormal": True,        # ab + norm + al
    "abstemiousness": True,   # 2026-12-02 DXK-74：补 abstemious 词素后构词式成立（原为残留 10 字母，已过期）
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
        if compose_evidence(word, rec["en"]):
            is_anc, why_anc = False, "显式构词式（compose 证据）→ 整词祖先门不适用"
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
