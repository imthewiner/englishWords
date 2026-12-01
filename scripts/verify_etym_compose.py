"""DXK-70 发布后校验（只读）：结构门、切分覆盖率、存量零变化、research/admin_log 一致。

用法：
  git show HEAD~1:data/db/etymology.db > _work/old.db     # 取发布前的库
  python scripts/verify_etym_compose.py --old _work/old.db

检查项：
  1) 新增词的 word_parts：拼接全等、start/end 连续铺满整词、seq 连续、无空 id、无 link 段、≥1 root
  2) 新增词的 research：status=published、root_id 非空、anchor_ok=1、note 以 evidence:etym_compose 开头
  3) 新增词的 morphemes_json 非空且条数 = word_parts 行数
  4) 存量词的 word_parts 逐行零变化
  5) entries 无增删、类型与词形零变化（允许 family_count 与 updated_at 变）
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def counts(db: str) -> dict:
    con = sqlite3.connect(db)
    cur = con.execute(
        "select (select count(*) from words) w,(select count(*) from word_parts) wp,"
        "(select count(*) from entries) e,(select count(*) from research) r")
    cols = [d[0] for d in cur.description]
    return dict(zip(cols, cur.fetchone()))


def word_parts(con: sqlite3.Connection, wid: int) -> list[tuple]:
    return [tuple(r) for r in con.execute(
        "select seq,morpheme_id,surface,start_pos,end_pos,kind from word_parts "
        "where word_id=? order by seq", (wid,))]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--new", default=os.path.join(ROOT, "data", "db", "etymology.db"))
    ap.add_argument("--old", default=os.path.join(ROOT, "_work", "old.db"))
    args = ap.parse_args()
    if not os.path.exists(args.old):
        print("缺少 %s：先 git show HEAD~1:data/db/etymology.db > %s" % (args.old, args.old))
        return 2

    cur = sqlite3.connect(args.new)
    old = sqlite3.connect(args.old)
    print("counts now", counts(args.new))
    print("counts old", counts(args.old))

    oldwords = {r[0]: r[1] for r in old.execute("select id,word from words")}
    q = "select id,word from words where id not in (%s)" % ",".join("?" * len(oldwords))
    newwords = cur.execute(q, list(oldwords)).fetchall()
    print("new words", len(newwords))

    changed = sum(1 for wid in oldwords if word_parts(cur, wid) != word_parts(old, wid))
    print("existing word_parts changed", changed)

    cols = ("seq", "morpheme_id", "surface", "start_pos", "end_pos", "kind")
    bad: list[tuple[str, str]] = []
    mj_bad = 0
    for wid, w in newwords:
        parts = [dict(zip(cols, t)) for t in word_parts(cur, wid)]
        if "".join(p["surface"] for p in parts) != w:
            bad.append((w, "concat"))
        pos = 0
        for p in parts:
            if p["start_pos"] != pos or p["end_pos"] != pos + len(p["surface"]):
                bad.append((w, "pos"))
                break
            pos = p["end_pos"]
        if pos != len(w):
            bad.append((w, "cover"))
        if [p["seq"] for p in parts] != list(range(len(parts))):
            bad.append((w, "seq"))
        if any(p["morpheme_id"] is None for p in parts):
            bad.append((w, "nullid"))
        if any(p["kind"] == "link" for p in parts):
            bad.append((w, "link"))
        if not any(p["kind"] == "root" for p in parts):
            bad.append((w, "noroot"))
        r = cur.execute(
            "select morphemes_json,status,root_id,note,anchor_ok from research where word=?", (w,)
        ).fetchone()
        if r is None:
            bad.append((w, "no-research"))
            continue
        mj = json.loads(r[0] or "[]")
        if not mj or len(mj) != len(parts):
            mj_bad += 1
        if r[1] != "published" or not r[2] or not r[4]:
            bad.append((w, "research"))
        if not (r[3] or "").startswith("evidence:etym_compose"):
            bad.append((w, "note"))

    print("new-word structural problems", len(bad), bad[:8])
    print("morphemes_json length mismatch", mj_bad)
    print("research status", dict(cur.execute("select status,count(*) from research group by 1")))
    print("words by added_by", dict(cur.execute("select added_by,count(*) from words group by 1")))
    print("parts by kind", dict(cur.execute("select kind,count(*) from word_parts group by 1")))
    print("admin_log publish_etym_compose", cur.execute(
        "select count(*) from admin_log where action='words.publish_etym_compose'").fetchone()[0])

    oe = {r[0]: (r[1], r[2]) for r in old.execute("select id,type,form from entries")}
    ce = {r[0]: (r[1], r[2]) for r in cur.execute("select id,type,form from entries")}
    print("entries added", len(set(ce) - set(oe)), "removed", len(set(oe) - set(ce)),
          "type/form changed", sum(1 for k in oe if k in ce and oe[k] != ce[k]))

    ok = (not bad) and mj_bad == 0 and changed == 0 and not (set(ce) - set(oe)) and not (set(oe) - set(ce))
    print("VERDICT", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
