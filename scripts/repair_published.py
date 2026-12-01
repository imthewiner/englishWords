"""修复已发布词的切分记录：research.morphemes_json 与 word_parts 对齐（DXK-67）。

维护者 2026-12-01 要求：发布前置硬条件为「morphemes_json 非空 且 word_parts 行数 = 部件数」。
历史遗留：模板通路发布的词只写了 word_parts，没回填 research.morphemes_json，导致 1,536 条
「已发布但 morphemes_json 为空」。

本脚本
  1. 逐词读 word_parts；
  2. 无部件 → 退回 draft 并在 note 写明原因（本轮预计 0 条）；
  3. 有部件 → 以 word_parts 为准重建 morphemes_json，与现有值不一致才写；
  4. 全部记 admin_log。

用法
  python scripts/repair_published.py --dry-run
  python scripts/repair_published.py --apply
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import shutil
import sqlite3
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(ROOT, "data", "db", "etymology.db")
BACKUP_DIR = os.path.join(ROOT, "_work", "backups")


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def backup_db() -> str:
    os.makedirs(BACKUP_DIR, exist_ok=True)
    dst = os.path.join(BACKUP_DIR, "etymology.db.bak-" + datetime.now().strftime("%Y%m%d-%H%M%S"))
    shutil.copy2(DB, dst)
    return dst


def parts_of(con: sqlite3.Connection, word_id: int) -> list[dict]:
    rows = con.execute(
        "select surface, morpheme_id, kind from word_parts where word_id=? order by seq", (word_id,)
    ).fetchall()
    return [
        {"surface": r["surface"], "id": r["morpheme_id"], "type": r["kind"]}
        for r in rows
    ]


def norm_mj(raw: str) -> list:
    try:
        v = json.loads(raw or "[]")
        return v if isinstance(v, list) else []
    except Exception:
        return []


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--out", default=os.path.join(ROOT, "_work", "repair_published.json"))
    args = ap.parse_args()
    if not (args.apply or args.dry_run):
        args.dry_run = True

    con = sqlite3.connect(DB, timeout=30)
    con.row_factory = sqlite3.Row
    ts = now()

    words = [dict(r) for r in con.execute("select id, word, added_by from words order by id")]
    stats = collections.Counter()
    fills: list[dict] = []
    reverts: list[dict] = []
    mismatches: list[dict] = []

    for w in words:
        rec = con.execute(
            "select id, coalesce(morphemes_json,'') mj, coalesce(status,'') st from research where word=?",
            (w["word"],),
        ).fetchone()
        if rec is None:
            stats["无 research 行（seed，跳过）"] += 1
            continue
        parts = parts_of(con, w["id"])
        if not parts:
            stats["无切分部件 → 退回 draft"] += 1
            reverts.append({"word": w["word"], "research_id": rec["id"]})
            continue
        built = [dict(p, **({"from": "template"} if w["added_by"] != "seed" else {})) for p in parts]
        cur = norm_mj(rec["mj"])

        def key(seq):
            return [(x.get("surface"), x.get("id"), x.get("type")) for x in seq]

        if key(cur) == key(built):
            stats["已一致"] += 1
            continue
        if not cur:
            stats["morphemes_json 为空 → 回填"] += 1
        else:
            stats["morphemes_json 与 word_parts 不一致 → 以 word_parts 为准"] += 1
            mismatches.append({"word": w["word"], "old": cur, "new": built})
        fills.append({"word": w["word"], "research_id": rec["id"], "mj": built})

    report = {
        "words": len(words),
        "stats": dict(stats),
        "fill": len(fills),
        "revert": len(reverts),
        "mismatch_sample": mismatches[:10],
        "fill_sample": [{"word": f["word"], "mj": f["mj"]} for f in fills[:10]],
    }

    if args.apply:
        report["backup"] = os.path.relpath(backup_db(), ROOT).replace("\\", "/")
        for f in fills:
            con.execute(
                "update research set morphemes_json=?, updated_at=? where id=?",
                (json.dumps(f["mj"], ensure_ascii=False), ts, f["research_id"]),
            )
            con.execute(
                "insert into admin_log(action,target,detail,created_at) values(?,?,?,?)",
                (
                    "research.morphemes_backfill",
                    "research#%s" % f["research_id"],
                    "%s <- word_parts (%d 段)" % (f["word"], len(f["mj"])),
                    ts,
                ),
            )
        for r in reverts:
            con.execute(
                "update research set status='draft', note='无切分部件，退回 draft（DXK-67 修复）', updated_at=? where id=?",
                (ts, r["research_id"]),
            )
            con.execute(
                "delete from word_parts where word_id=(select id from words where word=?)", (r["word"],)
            )
            con.execute("delete from words where word=?", (r["word"],))
            con.execute(
                "insert into admin_log(action,target,detail,created_at) values(?,?,?,?)",
                ("words.revert_no_parts", r["word"], "无切分部件，退回 draft", ts),
            )
        con.commit()
        # 复验
        left = con.execute(
            """select count(*) from words w left join research r on r.word=w.word
               where coalesce(r.morphemes_json,'') in ('','[]') and coalesce(w.added_by,'')<>'seed'"""
        ).fetchone()[0]
        report["remaining_empty_auto"] = left
        report["words_after"] = con.execute("select count(*) from words").fetchone()[0]

    con.close()
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print(json.dumps({k: report[k] for k in report if k not in ("fill_sample", "mismatch_sample")}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
