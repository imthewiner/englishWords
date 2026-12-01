"""给模板发布的挡下词分类，说明每条为什么仍挡（DXK-68 回报用）。

不复制判定逻辑——直接调 publish_templates.plan()，用它的逐词 detail 分桶。
分桶口径（缺的部件属于哪一类）：
  A 需 root，但该形在 kaikki 白名单里是真词缀（真词缀又被要求当 root）
  B 需 root，但该形不在白名单、也不是独立词（黏着形式，按规则不动）
  C 需词缀，但该形只有字母条目（单字母部件 df<30 不建档）
  E 该形一条条目都没有
另按 plan 的 reason 保留「无 root」「部件含非字母」「残留过大」。

用法：python scripts/blocked_breakdown.py [--db data/db/etymology.db] [--file _work/tpl_affix.jsonl]
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import sqlite3
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import publish_templates as PT  # noqa: E402

DB = os.path.join(ROOT, "data", "db", "etymology.db")
SRC = os.path.join(ROOT, "_work", "tpl_affix.jsonl")
WHITELIST = os.path.join(ROOT, "_work", "affix_whitelist.json")

LABEL = {
    "A": "A 需 root，但该形是白名单里的真词缀",
    "B": "B 需 root，但该形不在白名单、也不是独立词（黏着）",
    "C": "C 需词缀，但只有字母条目（单字母 df<30 不建档）",
    "E": "E 该形没有任何条目",
    "无 root": "E 无 root（部件全是词缀）",
    "部件含非字母": "D 部件含非字母（连字符等）",
    "残留过大": "残留过大",
    "拼接不全等": "拼接不全等",
}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=DB)
    ap.add_argument("--file", default=SRC)
    ap.add_argument("--examples", type=int, default=6)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--out", default=os.path.join(ROOT, "_work", "blocked_breakdown.json"))
    args = ap.parse_args()

    wl = {k: set(v) for k, v in json.load(open(WHITELIST, encoding="utf-8"))["counts"].items()}
    evidence = wl["prefix"] | wl["suffix"] | wl["combining"]
    master = PT.load_master()

    rows = [json.loads(l) for l in open(args.file, encoding="utf-8") if l.strip()]
    rows = [{"word": r["word"].lower(), "parts": [str(x).strip().lower() for x in r["parts"]]}
            for r in rows]

    con = sqlite3.connect(args.db, timeout=60)
    p = PT.plan(con, rows, 1, 1, False, master)
    con.close()

    bucket: dict[str, list] = collections.defaultdict(list)
    for d in p["detail"]:
        if d["reason"] in ("无 root", "部件含非字母", "残留过大", "拼接不全等"):
            bucket[d["reason"]].append(d["word"])
            continue
        cats = []
        for f, t in d["need"]:
            has = set(d["has"].get(f, []))
            if t == "root" and f in evidence:
                cats.append("A")
            elif t == "root" and f not in master:
                cats.append("B")
            elif "letter" in has:
                cats.append("C")
            elif has:
                cats.append("A")       # 有同形条目但类型不合（同形异类）
            else:
                cats.append("E")
        bucket["/".join(sorted(set(cats)))].append(d["word"])

    out = {
        "db": os.path.relpath(args.db, ROOT).replace("\\", "/"),
        "publishable": len(p["pub"]),
        "blocked_total": len(p["detail"]),
        "buckets": {k: len(v) for k, v in sorted(bucket.items(), key=lambda kv: -len(kv[1]))},
        "examples": {k: v[:args.examples] for k, v in sorted(bucket.items(), key=lambda kv: -len(kv[1]))},
        "stats": dict(p["stats"]),
    }
    with open(args.out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)

    print(json.dumps({k: out[k] for k in ("db", "publishable", "blocked_total", "stats")},
                     ensure_ascii=False, indent=1))
    print("\n挡下按原因分：")
    for k, v in sorted(bucket.items(), key=lambda kv: -len(kv[1])):
        print("  %-52s %3d  %s" % (LABEL.get(k, k), len(v), v[:args.examples]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
