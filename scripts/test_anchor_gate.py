"""硬门回归用例：证据锚定口径改动不得把该过的词挡住，也不得把该挡的放进来。

两部分：
  A. 函数级（不依赖库状态）：etymon 折叠与屈折容忍
     - abrogō  vs 原文 abrogare   → 命中（屈折 + 变音折叠）
     - portāre vs 原文 portare    → 命中（变音折叠）
     - manus   vs 原文 man + hunt → 不命中（前缀下限 4，守卫不被改松）
  B. 库级：四个词的发布判定
     - abandonment 无根           → 不可发布
     - manhunt     etymon manus   → 不可发布
     - monument    mon 误配 mono  → 不可发布
     - abnormal    norma 锚定     → 可发布

用法：python scripts/test_anchor_gate.py   （控制台为 GBK 也不会崩）
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys

# Windows 默认 GBK 控制台打希腊字母会 UnicodeEncodeError，先把 stdout 切成 utf-8
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import evidence_gate  # noqa: E402

DB = os.path.join(ROOT, "data", "db", "etymology.db")

FUNC_CASES = [
    ("abrogō", "First attested in 1526, from Latin abrogare, present active infinitive of abrogō.", True),
    ("portāre", "Borrowed from Latin portare, present active infinitive of portō.", True),
    ("manus", "From Middle English man + hunt.", False),
]
DB_CASES = {
    # 2026-12-02 DXK-74：abandon 已有 root 且原文写 abandon + -ment，按 compose 证据可发布。
    # 旧断言「无根」前提（bandon 整词祖先）已过期；manhunt / monument 仍必须拒。
    "abandonment": True,
    "manhunt": False,
    "monument": False,
    "abnormal": True,
}


def main() -> int:
    rows = []
    ok = 0
    total = 0

    for et, text, expect in FUNC_CASES:
        total += 1
        got = evidence_gate.etymon_present(et, text)
        passed = got == expect
        ok += 1 if passed else 0
        rows.append(
            {
                "case": "etymon_present(%s)" % et,
                "expect": expect,
                "got": got,
                "result": "PASS" if passed else "FAIL",
            }
        )

    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    for word, expect in DB_CASES.items():
        total += 1
        rec = con.execute(
            "select id,word,root_id,coalesce(etymology_en,'') en,coalesce(morphemes_json,'[]') mj,"
            " coalesce(anchor_ok,0) aok from research where word=?",
            (word,),
        ).fetchone()
        if not rec:
            rows.append({"case": word, "result": "MISSING"})
            continue
        parts = json.loads(rec["mj"])
        computed, why = (
            evidence_gate.anchor_for_entry(con, rec["root_id"], rec["en"]) if rec["root_id"] else (False, "无根")
        )
        publishable = bool(rec["root_id"]) and computed
        passed = publishable == expect
        ok += 1 if passed else 0
        rows.append(
            {
                "case": word,
                "expect_publishable": expect,
                "root": rec["root_id"],
                "parts": " + ".join("%s[%s]" % (p["surface"], p.get("id")) for p in parts),
                "anchor_ok_db": rec["aok"],
                "anchor_computed": computed,
                "why": why,
                "result": "PASS" if passed else "FAIL",
            }
        )

    con.close()
    print(json.dumps({"cases": total, "pass": ok, "detail": rows}, ensure_ascii=False, indent=2))
    return 0 if ok == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
