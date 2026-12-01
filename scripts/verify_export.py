"""DXK-73 H 阶段 任务2：全量 Markdown 导出与一致性校验。

做三件事：
  1. 跑 export_md.py（全量导出）；
  2. 校验 Markdown 与数据库一致：索引计数、探源草稿条数、信息源总表行数；
  3. 抽 20 条已发布单词（按词序等距取，跨字母段），核对 word_parts 拼接 === 单词、≥1 root。

用法：python scripts/verify_export.py [--db ...] [--sample 20]
退出码 0 = 全过；1 = 有不一致。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import export_md  # noqa: E402

DB = os.path.join(ROOT, "data", "db", "etymology.db")
MD = os.path.join(ROOT, "data", "md")


def read(path: str) -> str:
    with open(path, encoding="utf-8") as f:
        return f.read()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=DB)
    ap.add_argument("--md", default=MD)
    ap.add_argument("--sample", type=int, default=20)
    args = ap.parse_args()

    export_md.DB = args.db
    export_md.MD = args.md
    export_md.main()

    con = sqlite3.connect(args.db)
    con.row_factory = sqlite3.Row
    db_counts = {
        "letters": con.execute("select count(*) from entries where type='letter'").fetchone()[0],
        "roots": con.execute("select count(*) from entries where type='root'").fetchone()[0],
        "affixes": con.execute("select count(*) from entries where type in ('prefix','suffix')").fetchone()[0],
        "words": con.execute("select count(*) from words").fetchone()[0],
        "evidence": con.execute("select count(*) from evidence").fetchone()[0],
        "research": con.execute("select count(*) from research").fetchone()[0],
    }

    checks: list[dict] = []

    def check(name: str, ok: bool, detail: str) -> None:
        checks.append({"check": name, "ok": bool(ok), "detail": detail})

    index = read(os.path.join(args.md, "00-索引.md"))
    for label, key in (("字母", "letters"), ("词根", "roots"), ("单词", "words"),
                       ("信息源", "evidence"), ("网络探源", "research")):
        m = re.search(rf"- {label}：(\d+)", index)
        got = int(m.group(1)) if m else -1
        check(f"索引.{label}", got == db_counts[key], f"md={got} db={db_counts[key]}")
    m = re.search(r"- 前缀/后缀：(\d+)", index)
    got = int(m.group(1)) if m else -1
    check("索引.前缀/后缀", got == db_counts["affixes"], f"md={got} db={db_counts['affixes']}")

    drafts = read(os.path.join(args.md, "98-探源草稿.md"))
    n_drafts = len(re.findall(r"(?m)^## ", drafts))
    check("98-探源草稿 条数", n_drafts == db_counts["research"],
          f"md={n_drafts} db={db_counts['research']}")

    sources = read(os.path.join(args.md, "99-信息源总表.md"))
    n_rows = len([l for l in sources.splitlines() if l.startswith("| ") and not l.startswith("| ---")]) - 1
    check("99-信息源总表 行数", n_rows == db_counts["evidence"],
          f"md={n_rows} db={db_counts['evidence']}")

    words = list(con.execute(
        "select id, word, root_id from words order by word"
    ))
    n = max(1, args.sample)
    step = max(1, len(words) // n)
    picked = words[::step][:n]
    bad: list[str] = []
    for w in picked:
        parts = list(con.execute(
            "select surface, morpheme_id, seq from word_parts where word_id=? order by seq", (w["id"],)
        ))
        joined = "".join(p["surface"] for p in parts)
        if not parts:
            bad.append(f"{w['word']}: 无 word_parts")
            continue
        if joined.lower() != w["word"].lower():
            bad.append(f"{w['word']}: 拼接 '{joined}' 不等于单词")
        if not any(c["type"] == "root" for c in con.execute(
            "select e.type from word_parts p join entries e on e.id=p.morpheme_id where p.word_id=?",
            (w["id"],),
        )):
            bad.append(f"{w['word']}: 无 root 部件")
        if w["root_id"] and not con.execute(
            "select 1 from entries where id=? and type='root'", (w["root_id"],)
        ).fetchone():
            bad.append(f"{w['word']}: root_id={w['root_id']} 不是库内 root")
    check(f"抽 {len(picked)} 条已发布词", not bad, "全部通过" if not bad else "；".join(bad[:8]))

    con.close()
    ok = all(c["ok"] for c in checks)
    print(json.dumps({
        "ok": ok,
        "db_counts": db_counts,
        "sample": [w["word"] for w in picked],
        "checks": checks,
    }, ensure_ascii=False, indent=1))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
