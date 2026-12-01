"""证据锚定判定（只读）：词根是否在 etymology_en 里以词素位置出现。

规则（维护者 2026-12-01 授权口径）：
  词根形式（entry.form 及其 variants）在原文里以
    - 独立词形出现（前后不是字母），或
    - 带连字符的词素写法出现（-rog- / rog- / -rog），或
    - 原文自身的连字符切分里出现（ab- + rog-）
  视为「锚定」；只按覆盖率匹配到的子串不算锚定。

用法：
  python scripts/evidence_gate.py                 # 统计全库 draft
  python scripts/evidence_gate.py --words a,b,c   # 只看指定单词
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
import unicodedata

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(ROOT, "data", "db", "etymology.db")


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"[^a-z]", "", s.lower())


def forms_of(con, entry_id: str) -> set[str]:
    row = con.execute("select form,coalesce(extra_json,'') from entries where id=?", (entry_id,)).fetchone()
    if not row:
        return set()
    out = {str(row[0]).strip("-").lower()}
    try:
        for v in json.loads(row[1] or "{}").get("variants", []) or []:
            out.add(str(v).strip("-").lower())
    except Exception:
        pass
    return {x for x in out if x}


def anchored(forms: set[str], text: str) -> bool:
    if not text:
        return False
    low = text.lower()
    for f in forms:
        bare = norm(f)
        if len(bare) < 3:
            continue
        # 独立词形：前后不是字母
        if re.search(r"(?<![a-z])" + re.escape(f) + r"(?![a-z])", low):
            return True
        # 连字符词素写法：-rog- / rog- / -rog
        if re.search(r"(?<![a-z])-?" + re.escape(bare) + r"-?(?![a-z])", low):
            return True
        # 原文切分里出现：ab- + rog-
        if re.search(r"\b" + re.escape(bare) + r"-\b", low):
            return True
    return False


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--words", default="")
    ap.add_argument("--out", default=os.path.join(ROOT, "_work", "evidence_gate.json"))
    args = ap.parse_args()

    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    only = {w.strip().lower() for w in args.words.split(",") if w.strip()}
    rows = [
        dict(r)
        for r in con.execute(
            "select id,word,root_id,coalesce(etymology_en,'') en,coalesce(confidence,'') cf,status"
            " from research where status in ('draft','published')"
        )
    ]
    if only:
        rows = [r for r in rows if r["word"].lower() in only]

    res = {"total": len(rows), "with_root": 0, "anchored": 0, "downgraded_by_coverage": 0, "details": []}
    for r in rows:
        if not r["root_id"]:
            continue
        res["with_root"] += 1
        ok = anchored(forms_of(con, r["root_id"]), r["en"])
        if ok:
            res["anchored"] += 1
            if r["cf"] != "high":
                res["downgraded_by_coverage"] += 1
                res["details"].append({"word": r["word"], "root": r["root_id"], "conf": r["cf"]})
    res["anchored_pct"] = round(100.0 * res["anchored"] / max(res["total"], 1), 1)
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(res, f, ensure_ascii=False, indent=2)
    print(json.dumps({k: res[k] for k in ("total", "with_root", "anchored", "downgraded_by_coverage", "anchored_pct")}, ensure_ascii=False))
    con.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
