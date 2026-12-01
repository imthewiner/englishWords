"""DXK-74：给剩余 no_morpheme 打不可分解标签（note），不再反复尝试。

分类（保守，按原文与构词式证据）：
  whole_word_loan  原文明确整词借入（Borrowed/From 的外语形式与被收录词同形）
  proper_name_base 缺的部件是专名/人名地名（原文里首字母大写）
  hyphen_compound  缺的部件是连字符复合词基（dog-ear、half-hour）
  undecomposable   其余（残片、单字母、无可用词基）

只改 research.note，不改 status / words。逐类计数并记 admin_log。

用法：python scripts/tag_undecomposable.py [--dry-run|--apply]
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import re
import sqlite3
import sys
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(ROOT, "data", "db", "etymology.db")
PLAN = os.path.join(ROOT, "_work", "i_no_morpheme.json")


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def classify(word: str, missing: list[str], txt: str) -> str:
    if any("-" in p for p in missing) or "-" in word:
        return "hyphen_compound"
    for p in missing:
        if len(p) > 1 and re.search(r"(?<![A-Za-z])" + re.escape(p) + r"(?![a-z])", txt or "", re.I):
            pass
        if re.search(r"(?<![A-Za-z])" + re.escape(p)[:1].upper() + re.escape(p)[1:] + r"(?![a-z])", txt or ""):
            return "proper_name_base"
    # 整词借入：Borrowed/From <Lang> <form>，form 与词同形或为词的前缀（≥5 字母）
    for m in re.finditer(r"(?:Borrowed from|From|Via)\s+[A-Z][A-Za-z ]*\s+([A-Za-z\u00c0-\u024f\-]{4,})", txt or ""):
        src = m.group(1).lower().replace("-", "")
        w = word.replace("-", "")
        if src == w or (len(src) >= 5 and w.startswith(src[:5])):
            return "whole_word_loan"
    return "undecomposable"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    if not (args.apply or args.dry_run):
        args.dry_run = True

    plan = json.load(open(PLAN, encoding="utf-8"))
    rows = plan.get("rows", [])
    con = sqlite3.connect(DB, timeout=60)
    con.row_factory = sqlite3.Row
    etym = {str(r[0]).lower(): (r[1] or "") for r in con.execute("select word, etymology_en from research")}
    todo = []
    counts = collections.Counter()
    for r in rows:
        w = r["word"]
        note = classify(w, r.get("missing") or [], etym.get(w, ""))
        counts[note] += 1
        todo.append({"word": w, "missing": r.get("missing") or [], "note": note})
    out = {"generated_at": now(), "words": len(todo), "counts": dict(counts), "rows": todo}
    if args.apply and todo:
        ts = now()
        for t in todo:
            con.execute(
                "update research set note = coalesce(nullif(note,''),'') || ? , updated_at=? where word=?",
                (" | note=%s（DXK-74：不可再分解，停止尝试）" % t["note"], ts, t["word"]),
            )
        con.execute(
            "insert into admin_log(action,target,detail,created_at) values(?,?,?,?)",
            ("research.tag_undecomposable", "batch",
             "no_morpheme 剩余 %d 条打标：%s" % (len(todo), json.dumps(dict(counts), ensure_ascii=False)), ts),
        )
        con.commit()
        out["applied"] = len(todo)
    con.close()
    outp = os.path.join(ROOT, "data", "reports", "no_morpheme_residual.json")
    os.makedirs(os.path.dirname(outp), exist_ok=True)
    with open(outp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    print(json.dumps({k: out[k] for k in ("words", "counts", "applied") if k in out},
                     ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
