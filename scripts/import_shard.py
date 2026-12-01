"""串行入库：把分片 jsonl 导入 research，然后判分、发布、导出。唯一写库入口。

流程（单写者、单事务）：
  1. 备份 data/db/etymology.db；
  2. 校验必需字段（word 必有；draft 还须 etymology_en / source_url / retrieved_at）；
  3. 跳过 research 里已有的词（不覆盖任何既有行）；
  4. 一个事务写入全部新行；
  5. 用 entries 词素目录切分新行（切分需要库，所以放在导入侧）；
  6. evidence_gate --apply 重算 anchor_ok 与 confidence；
  7. 结构门 + anchor 门自动发布；export_md.py；
  8. 前后各记一条 admin_log。

用法：
  python scripts/import_shard.py --in data/research/shard-01.jsonl --dry-run
  python scripts/import_shard.py --in data/research/shard-01.jsonl --in data/research/shard-02.jsonl
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import evidence_gate  # noqa: E402
import research  # noqa: E402
import review_proposals as rp  # noqa: E402

DB = os.path.join(ROOT, "data", "db", "etymology.db")
BACKUP_DIR = os.path.join(ROOT, "_work", "backups")
REQUIRED_DRAFT = ("word", "etymology_en", "source_url", "retrieved_at")


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def load_jsonl(paths: list[str]) -> tuple[list[dict], dict]:
    rows: list[dict] = []
    stats = {"lines": 0, "bad_json": 0, "invalid": 0, "duplicate": 0}
    seen: set[str] = set()
    for p in paths:
        with open(p, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                stats["lines"] += 1
                try:
                    rec = json.loads(line)
                except Exception:
                    stats["bad_json"] += 1
                    continue
                word = str(rec.get("word", "")).strip().lower()
                if not word:
                    stats["invalid"] += 1
                    continue
                status = rec.get("status", "draft")
                if status == "error":
                    stats["invalid"] += 1
                    continue
                if status == "draft" and any(not str(rec.get(k, "")).strip() for k in REQUIRED_DRAFT):
                    stats["invalid"] += 1
                    continue
                if word in seen:
                    stats["duplicate"] += 1
                    continue
                seen.add(word)
                rec["word"] = word
                rows.append(rec)
    return rows, stats


def main() -> int:
    ap = argparse.ArgumentParser(description="分片 jsonl → research（唯一写库入口）")
    ap.add_argument("--in", dest="inputs", action="append", required=True, help="jsonl 文件，可重复")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--no-export", action="store_true", help="跳过 export_md.py")
    ap.add_argument("--out", default=os.path.join(ROOT, "_work", "import_report.json"))
    args = ap.parse_args()

    rows, stats = load_jsonl(args.inputs)
    if args.limit:
        rows = rows[: args.limit]

    con = sqlite3.connect(DB, timeout=30)
    con.row_factory = sqlite3.Row
    existing = {r[0] for r in con.execute("select word from research")}
    new_rows = [r for r in rows if r["word"] not in existing]
    skipped_existing = len(rows) - len(new_rows)
    report = {
        "mode": "dry-run" if args.dry_run else "apply",
        "inputs": [os.path.relpath(p, ROOT).replace("\\", "/") for p in args.inputs],
        "lines": stats["lines"],
        "valid": len(rows),
        "bad_json": stats["bad_json"],
        "invalid": stats["invalid"],
        "duplicate_in_file": stats["duplicate"],
        "already_in_db": skipped_existing,
        "to_insert": len(new_rows),
    }

    if args.dry_run or not new_rows:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        con.close()
        return 0

    # 1) 备份
    os.makedirs(BACKUP_DIR, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = os.path.join(BACKUP_DIR, "etymology.db.bak-%s" % stamp)
    con.close()
    shutil.copy2(DB, backup)
    con = sqlite3.connect(DB, timeout=30)
    con.row_factory = sqlite3.Row

    con.execute(
        "INSERT INTO admin_log(action,target,detail,created_at) VALUES(?,?,?,?)",
        ("shard.import.start", "batch:%s" % stamp, json.dumps(report, ensure_ascii=False), now()),
    )
    con.commit()

    # 2) 单事务写入
    inserted = 0
    with con:
        for r in new_rows:
            status = r.get("status", "draft")
            con.execute(
                """INSERT OR IGNORE INTO research(word,pos,gloss_zh,etymology_en,etymology_zh,summary_zh,
                     source_site,source_page,source_url,source_tier,source_label,morphemes_json,root_id,
                     confidence,status,note,created_at,updated_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    r["word"], "", "", r.get("etymology_en", ""), "", "",
                    r.get("source_site", research.WIKT), r.get("source_page", r["word"]),
                    r.get("source_url", ""), r.get("source_tier", "community"),
                    r.get("source_label", "Wiktionary · 英语词源"), "[]", None,
                    "low", status, r.get("note", ""),
                    r.get("retrieved_at", now()), r.get("retrieved_at", now()),
                ),
            )
            inserted += 1

    # 3) 切分（需要词素目录，放在导入侧）
    catalog = research.load_catalog(con)
    reseg = 0
    for r in new_rows:
        if r.get("status") == "no_source":
            continue
        pieces, cov = research.segment(r["word"], catalog)
        root = research.pick_root(pieces)
        if not root:
            pieces = []
        conf = "high" if (root and cov >= 0.85) else ("medium" if (root and cov >= 0.65) else "low")
        con.execute(
            "update research set morphemes_json=?, root_id=?, confidence=? where word=?",
            (json.dumps(pieces, ensure_ascii=False), root, conf, r["word"]),
        )
        reseg += 1
    con.commit()

    # 4) 锚定判分 + 5) 发布
    anchor = evidence_gate.recompute(con) if hasattr(evidence_gate, "recompute") else None
    if anchor is None:
        subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "evidence_gate.py"), "--apply"], check=False)
    pub = rp.publish_structurally(con, gate="anchored")

    # 6) 导出
    exported = None
    if not args.no_export:
        p = subprocess.run(
            [sys.executable, os.path.join(ROOT, "scripts", "export_md.py")],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        exported = (p.stdout or p.stderr or "").strip().splitlines()[-1] if (p.stdout or p.stderr) else ""

    counts = {
        "words": con.execute("select count(*) from words").fetchone()[0],
        "research": con.execute("select count(*) from research").fetchone()[0],
        "published": con.execute("select count(*) from research where status='published'").fetchone()[0],
    }
    con.execute(
        "INSERT INTO admin_log(action,target,detail,created_at) VALUES(?,?,?,?)",
        (
            "shard.import.done",
            "batch:%s" % stamp,
            json.dumps({"inserted": inserted, "resegmented": reseg, "publish": pub, "counts": counts}, ensure_ascii=False),
            now(),
        ),
    )
    con.commit()
    con.close()

    report.update(
        {
            "inserted": inserted,
            "resegmented": reseg,
            "publish": pub,
            "counts": counts,
            "export": exported,
            "backup": os.path.relpath(backup, ROOT).replace("\\", "/"),
        }
    )
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
