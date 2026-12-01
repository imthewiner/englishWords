"""从 data/wordlists/master.txt 切批次，并报告词表覆盖进度。

标准依据：docs/AI-词源扩充标准.md 第 7.2 节——
  1. 从 master.txt 中筛选尚未进入 words、也未被标记 no_source/rejected 的词；
  2. 每 200 个写成一个批次文件，例如 data/wordlists/batch-001.txt。

说明：本脚本额外把「已有 research 草稿（draft/published）」的词也排除，
因为标准第 5 节与第 10 节都要求不要重复 lookup 覆盖草稿。

用法：
  python scripts/make_batch.py --report                 # 只看覆盖进度，不写文件
  python scripts/make_batch.py --index 1 --count 200    # 生成 batch-001.txt
"""
from __future__ import annotations

import argparse
import json
import os
import random
import sqlite3
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(ROOT, "data", "db", "etymology.db")
MASTER = os.path.join(ROOT, "data", "wordlists", "master.txt")
BATCH_DIR = os.path.join(ROOT, "data", "wordlists")


def load_master(path: str) -> list[str]:
    with open(path, "r", encoding="utf-8") as f:
        return [line.strip() for line in f if line.strip()]


def db_sets() -> tuple[set[str], dict[str, set[str]]]:
    con = sqlite3.connect(DB, timeout=20)
    try:
        words = {r[0] for r in con.execute("select word from words")}
        research: dict[str, set[str]] = {}
        for word, status in con.execute("select word, coalesce(status,'') from research"):
            research.setdefault(status or "unknown", set()).add(word)
    finally:
        con.close()
    return words, research


def report(master: list[str], words: set[str], research: dict[str, set[str]]) -> dict:
    all_research: set[str] = set()
    for s in research.values():
        all_research |= s
    in_words = [w for w in master if w in words]
    in_research = [w for w in master if w not in words and w in all_research]
    pending = [w for w in master if w not in words and w not in all_research]
    return {
        "master_total": len(master),
        "in_words": len(in_words),
        "in_research_draft_or_published": len(in_research),
        "pending": len(pending),
        "words_table_total": len(words),
        "research_by_status": {k: len(v) for k, v in sorted(research.items())},
        "coverage_pct": round(100.0 * (len(in_words) + len(in_research)) / max(len(master), 1), 2),
        "next_word": pending[0] if pending else None,
    }


def main() -> int:
    p = argparse.ArgumentParser(description="切分 master.txt 批次 / 报告覆盖进度")
    p.add_argument("--master", default=MASTER)
    p.add_argument("--index", type=int, default=0, help="批次序号，从 1 开始；0 表示不写批次文件")
    p.add_argument("--count", type=int, default=200)
    p.add_argument("--report", action="store_true")
    p.add_argument("--sample", default="", help="跨字母分层抽样，如 c,m,s,t：每个前缀各取 --count 个词")
    p.add_argument("--out", default="", help="输出文件（默认 batch-NNN.txt）")
    p.add_argument("--seed", type=int, default=20261201, help="抽样随机种子，保证可复现")
    args = p.parse_args()

    if args.sample:
        master = load_master(args.master)
        words, research = db_sets()
        info = report(master, words, research)
        all_research: set[str] = set()
        for s in research.values():
            all_research |= s
        picked: list[str] = []
        per: dict[str, int] = {}
        rng = random.Random(args.seed)
        for prefix in [x.strip().lower() for x in args.sample.split(",") if x.strip()]:
            bucket = [w for w in master if w.startswith(prefix) and w not in words and w not in all_research]
            take = rng.sample(bucket, min(args.count, len(bucket)))
            take.sort()
            picked += take
            per[prefix] = len(take)
        out = args.out or os.path.join(BATCH_DIR, "sample-001.txt")
        with open(out, "w", encoding="utf-8", newline="\n") as f:
            f.write("\n".join(picked) + "\n")
        info["sample_file"] = os.path.relpath(out, ROOT).replace("\\", "/")
        info["sample_size"] = len(picked)
        info["per_prefix"] = per
        print(json.dumps(info, ensure_ascii=False, indent=2))
        return 0

    master = load_master(args.master)
    words, research = db_sets()
    info = report(master, words, research)

    if args.index > 0:
        all_research: set[str] = set()
        for s in research.values():
            all_research |= s
        pending = [w for w in master if w not in words and w not in all_research]
        batch = pending[: args.count]
        if not batch:
            print(json.dumps({**info, "batch": None, "reason": "master 已全部处理"}, ensure_ascii=False, indent=2))
            return 0
        out = os.path.join(BATCH_DIR, f"batch-{args.index:03d}.txt")
        with open(out, "w", encoding="utf-8", newline="\n") as f:
            f.write("\n".join(batch) + "\n")
        info["batch_file"] = os.path.relpath(out, ROOT).replace("\\", "/")
        info["batch_size"] = len(batch)
        info["batch_first"] = batch[0]
        info["batch_last"] = batch[-1]

    print(json.dumps(info, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
