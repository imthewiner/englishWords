"""复合词守卫回归：两自由词拼接才挡，词缀/组合形式放行。

用例（维护者 2026-12-02 指定）：
  photograph    photo(prefix) + graph(root)    → 可发布
  manometer     man(root) + o(link) + meter    → 可发布（三部件本就不在守卫范围）
  abiotrophy    abio(prefix) + trophy(root)    → 可发布
  carload       car(root) + load(root)         → 挡（真复合；无词缀标注）
  pelt          pel(root) + t                  → 可发布（t 有 kaikki 词缀标注）

用法：python scripts/test_compound_guard.py
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import review_proposals as R  # noqa: E402

DB = os.path.join(ROOT, "data", "db", "etymology.db")

CASES = {
    "photograph": False,
    "manometer": False,
    "abiotrophy": False,
    "carload": True,
    "pelt": False,
}


def parts_of(con, word):
    wid = con.execute("select id from words where word=?", (word,)).fetchone()
    if wid:
        return [(r[0], r[1]) for r in con.execute(
            "select surface, kind from word_parts where word_id=? order by seq", (wid[0],))]
    row = con.execute("select morphemes_json from research where word=?", (word,)).fetchone()
    if not row or not row[0]:
        return []
    return [(p.get("surface", ""), p.get("type", "root")) for p in json.loads(row[0])]


def main() -> int:
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    known = {r["id"]: r["type"] for r in con.execute("select id,type from entries")}
    rows, ok = [], 0
    for word, expect in CASES.items():
        parts = parts_of(con, word)
        surfs = [s.lower() for s, _ in parts]
        pids = [None] * len(parts)
        # 用 (surface, type) 反查条目 id，模拟发布门的 known 判定
        for i, (s, k) in enumerate(parts):
            hit = con.execute("select id from entries where lower(replace(form,'-',''))=? and type=?",
                              (s.lower(), k)).fetchone()
            pids[i] = hit[0] if hit else None
        blocked = R.two_free_word_compound(surfs, pids, known)
        passed = blocked == expect
        ok += 1 if passed else 0
        rows.append({"word": word, "parts": parts, "blocked": blocked,
                     "expect_blocked": expect, "result": "PASS" if passed else "FAIL"})
    con.close()
    print(json.dumps({"cases": len(CASES), "pass": ok, "detail": rows}, ensure_ascii=False, indent=2))
    return 0 if ok == len(CASES) else 1


if __name__ == "__main__":
    raise SystemExit(main())
