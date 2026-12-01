"""把 shard 库合并进主库：按 word 去重，只补缺，不覆盖既有行。

用法：
  python -X utf8 scripts/merge_shard.py --shard-db _work/db/shard-01.db
  python -X utf8 scripts/merge_shard.py --shard-db _work/db/shard-01.db --main-db _work/db/merge-test.db
  python -X utf8 scripts/merge_shard.py --shard-db _work/db/shard-01.db --dry-run

规则（对应 docs/AI-词源扩充标准.md §7.2「写库必须串行」）：
- research 按 word 去重：主库已有该词 → 跳过，绝不覆盖（主库的 published/anchor 状态不可被副本冲掉）。
- entries 不合并：词素目录是全局共享表，只能由唯一写库者维护；发现副本有新增 entries 只报告不写。
- evidence 默认不合并（抓取阶段不产 evidence）；--include-evidence 时按
  (entry_id, site, page, url, quote 摘要) 去重后追加。
- 合并前后各写一条 admin_log，便于事后对账。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import sys
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MAIN_DB = os.path.join(ROOT, "data", "db", "etymology.db")


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def connect(path: str) -> sqlite3.Connection:
    con = sqlite3.connect(path, timeout=30)
    con.row_factory = sqlite3.Row
    return con


def columns(con: sqlite3.Connection, table: str) -> list[str]:
    return [r[1] for r in con.execute(f"PRAGMA table_info({table})")]


def count(con: sqlite3.Connection, table: str) -> int:
    try:
        return con.execute(f"select count(*) from {table}").fetchone()[0]
    except sqlite3.Error:
        return -1


def log(con: sqlite3.Connection, action: str, target: str, detail: dict) -> None:
    con.execute(
        "INSERT INTO admin_log(action,target,detail,created_at) VALUES(?,?,?,?)",
        (action, target, json.dumps(detail, ensure_ascii=False), now()),
    )
    con.commit()


def quote_key(row: sqlite3.Row) -> str:
    raw = "|".join(
        str(row[k] or "") for k in ("entry_id", "site", "page", "url")
    ) + "|" + str(row["quote"] or "")[:200]
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    ap = argparse.ArgumentParser(description="把 shard 库按 word 去重合并进主库")
    ap.add_argument("--shard-db", required=True)
    ap.add_argument("--main-db", default=MAIN_DB)
    ap.add_argument("--dry-run", action="store_true", help="只统计不写")
    ap.add_argument("--include-evidence", action="store_true", help="同时合并 evidence（默认不合并）")
    args = ap.parse_args()

    shard_path = os.path.abspath(args.shard_db)
    main_path = os.path.abspath(args.main_db)
    if shard_path == main_path:
        print("--shard-db 与 --main-db 不能是同一个文件", file=sys.stderr)
        return 2
    for p in (shard_path, main_path):
        if not os.path.exists(p):
            print(f"库不存在: {p}", file=sys.stderr)
            return 2

    shard = connect(shard_path)
    main = connect(main_path)
    try:
        main_cols = columns(main, "research")
        shard_cols = set(columns(shard, "research"))
        use_cols = [c for c in main_cols if c != "id" and c in shard_cols]
        dropped = sorted(shard_cols - set(main_cols) - {"id"})
        if dropped:
            print(f"[warn] shard 有主库没有的列，已忽略: {', '.join(dropped)}", file=sys.stderr)

        before = count(main, "research")
        shard_total = count(shard, "research")
        print(f"[start] 主库 {os.path.basename(main_path)} research={before}，"
              f"shard {os.path.basename(shard_path)} research={shard_total}")

        shard_entries = {r[0] for r in shard.execute("select id from entries")}
        main_entries = {r[0] for r in main.execute("select id from entries")}
        extra_entries = sorted(shard_entries - main_entries)
        if extra_entries:
            print(f"[warn] shard 有 {len(extra_entries)} 个主库没有的 entries（不合并，词素目录由唯一写库者维护）："
                  f"{', '.join(extra_entries[:8])}{' …' if len(extra_entries) > 8 else ''}",
                  file=sys.stderr)

        if not args.dry_run:
            log(main, "merge_shard_begin", os.path.basename(shard_path), {
                "shard_db": shard_path,
                "main_db": main_path,
                "research_before": before,
                "shard_research": shard_total,
            })

        existing = {r[0] for r in main.execute("select word from research")}
        placeholders = ",".join("?" for _ in use_cols)
        sql = f"INSERT INTO research({','.join(use_cols)}) VALUES({placeholders})"

        inserted = skipped = 0
        inserted_words: list[str] = []
        for row in shard.execute(f"select {','.join(use_cols)} from research order by id"):
            word = row["word"]
            if word in existing:
                skipped += 1
                continue
            inserted += 1
            inserted_words.append(word)
            existing.add(word)
            if not args.dry_run:
                main.execute(sql, [row[c] for c in use_cols])

        evidence_inserted = evidence_skipped = 0
        if args.include_evidence:
            seen = {quote_key(r) for r in main.execute("select * from evidence")}
            e_cols = [c for c in columns(main, "evidence") if c != "id" and c in set(columns(shard, "evidence"))]
            e_sql = f"INSERT INTO evidence({','.join(e_cols)}) VALUES({','.join('?' for _ in e_cols)})"
            for row in shard.execute(f"select {','.join(e_cols)} from evidence order by id"):
                k = quote_key(row)
                if k in seen:
                    evidence_skipped += 1
                    continue
                seen.add(k)
                evidence_inserted += 1
                if not args.dry_run:
                    main.execute(e_sql, [row[c] for c in e_cols])

        after = before + (0 if args.dry_run else inserted)
        detail = {
            "shard_db": shard_path,
            "main_db": main_path,
            "dry_run": args.dry_run,
            "research_before": before,
            "research_after": after,
            "inserted": inserted,
            "skipped": skipped,
            "evidence_inserted": evidence_inserted,
            "evidence_skipped": evidence_skipped,
            "extra_entries_ignored": len(extra_entries),
            "sample": inserted_words[:10],
        }

        if not args.dry_run:
            log(main, "merge_shard_end", os.path.basename(shard_path), detail)
            main.commit()
            after = count(main, "research")

        print(f"[done] 新增 {inserted}，跳过（已存在）{skipped}；主库 research {before} → {after}"
              + ("（dry-run，未写入）" if args.dry_run else ""))
        if args.include_evidence:
            print(f"[done] evidence 新增 {evidence_inserted}，跳过 {evidence_skipped}")
        print("MERGE_SUMMARY " + json.dumps(detail, ensure_ascii=False))
        return 0
    finally:
        main.close()
        shard.close()


if __name__ == "__main__":
    raise SystemExit(main())
