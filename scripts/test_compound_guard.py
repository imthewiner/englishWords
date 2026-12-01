"""复合词守卫回归：两自由词 + 本词构词式无连字符才挡。

用例（维护者 2026-12-02 指定）：
  network      net + work        → 挡（work 有后缀词条，但这里是自由词中心语）
  chamberpot   chamber + pot     → 挡
  football     foot + ball       → 挡
  highway      high + way        → 挡
  carload      car + load        → 挡
  photograph   photo- + -graph   → 放行（连字符证据）
  afterbirth   after- + birth    → 放行

另断言：白名单里有标注不妨碍判复合（work 是后缀条目，network 仍挡）。

用法：
  python scripts/test_compound_guard.py            # 7+1 用例
  python scripts/test_compound_guard.py --backtest # 回测 911 条已回滚词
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
    "network": True,
    "chamberpot": True,
    "football": True,
    "highway": True,
    "carload": True,
    "photograph": False,
    "afterbirth": False,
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


def pids_of(con, parts):
    out = []
    for s, k in parts:
        hit = con.execute("select id from entries where lower(replace(form,'-',''))=? and type=?",
                          (s.lower(), k)).fetchone()
        out.append(hit[0] if hit else None)
    return out


def main() -> int:
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    known = {r["id"]: r["type"] for r in con.execute("select id,type from entries")}
    etym = {str(r[0]).lower(): (r[1] or "") for r in con.execute("select word,etymology_en from research")}

    if "--backtest" in sys.argv:
        rows = list(con.execute(
            "select r.word from admin_log a join research r on r.id=cast(substr(a.target,10) as integer) "
            "where a.action='words.compound_revert'"))
        words = [r["word"] for r in rows]
        blocked = 0
        misses = []
        for w in words:
            parts = parts_of(con, w)
            surfs = [s.lower() for s, _ in parts]
            if R.two_free_word_compound(w, surfs, pids_of(con, parts), known, etym.get(w.lower(), "")):
                blocked += 1
            else:
                misses.append((w, parts))
        print(json.dumps({"total": len(words), "blocked": blocked, "missed": len(misses),
                          "miss_sample": misses[:10]}, ensure_ascii=False, indent=2))
        con.close()
        return 0 if blocked == len(words) else 1

    rows, ok = [], 0
    for word, expect in CASES.items():
        parts = parts_of(con, word)
        surfs = [s.lower() for s, _ in parts]
        blocked = R.two_free_word_compound(word, surfs, pids_of(con, parts), known, etym.get(word, ""))
        passed = blocked == expect
        ok += 1 if passed else 0
        rows.append({"word": word, "parts": parts, "blocked": blocked,
                     "expect_blocked": expect, "result": "PASS" if passed else "FAIL"})

    # 白名单标注不妨碍判复合：work 是后缀词条，network 仍必须挡
    case = "work in affix forms and network still blocked"
    cond = ("work" in R.kaikki_affix_forms()
            and R.two_free_word_compound("network", ["net", "work"],
                                         pids_of(con, parts_of(con, "network")), known,
                                         etym.get("network", "")))
    ok += 1 if cond else 0
    rows.append({"case": case, "ok": cond, "result": "PASS" if cond else "FAIL"})
    con.close()
    print(json.dumps({"cases": len(rows), "pass": ok, "detail": rows}, ensure_ascii=False, indent=2))
    return 0 if ok == len(rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
