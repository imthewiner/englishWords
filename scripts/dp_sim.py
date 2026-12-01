"""DP 模拟：master 随机取样，对比收紧前后的可发布率（DXK-67）。

可发布判定 = 切分成功 + 有 root + 残留门通过（不含证据门）。

用法：python scripts/dp_sim.py [--n 400] [--seed 20261201]
"""
from __future__ import annotations

import argparse
import json
import os
import random
import sqlite3
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import research  # noqa: E402

DB = os.path.join(ROOT, "data", "db", "etymology.db")
MASTER = os.path.join(ROOT, "data", "wordlists", "master.txt")


def old_residue_ok(pieces: list[dict], word: str, max_link: int = 3, max_ratio: float = 0.30):
    """收紧前的口径：单段≥3 拒 / 全词≥30% 拒，单字母 link 免计。"""
    links = [p for p in pieces if not p.get("id")]
    longest = max((len(str(p.get("surface", ""))) for p in links), default=0)
    total = sum(len(str(p.get("surface", ""))) for p in links if len(str(p.get("surface", ""))) > 1)
    ratio = total / max(len(word), 1)
    if longest >= max_link:
        return False, "单段残留 %d 个字母" % longest
    if ratio >= max_ratio:
        return False, "残留占词长 %.0f%%" % (ratio * 100)
    return True, "ok"


def seg_str(pieces):
    return "|".join(str(p.get("surface", "")) for p in pieces)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=400)
    ap.add_argument("--seed", type=int, default=20261201)
    ap.add_argument("--db", default=DB)
    ap.add_argument("--dump", action="store_true", help="输出每个抽样词的切分与判定（前后对比用）")
    ap.add_argument("--out", default=os.path.join(ROOT, "_work", "dp_sim.json"))
    args = ap.parse_args()

    with open(MASTER, encoding="utf-8") as f:
        words = [l.strip() for l in f if l.strip()]
    random.seed(args.seed)
    sample = random.sample(words, min(args.n, len(words)))

    con = sqlite3.connect(args.db)
    con.row_factory = sqlite3.Row
    cat = research.load_catalog(con)
    con.close()

    before = after = 0
    blocked = []
    rows = []
    for w in sample:
        pieces, _cov = research.segment(w, cat)
        if not pieces or not research.pick_root(pieces):
            rows.append({"word": w, "seg": "", "ok_old": False, "ok_new": False,
                         "has_root": False, "why_new": "未切分或无 root"})
            continue
        ok_old, why_old = old_residue_ok(pieces, w)
        ok_new, why_new = research.residue_ok(pieces, w)
        rows.append({"word": w, "seg": seg_str(pieces), "ok_old": ok_old, "ok_new": ok_new,
                     "has_root": True, "why_new": why_new})
        if ok_old:
            before += 1
        if ok_new:
            after += 1
        elif ok_old:
            blocked.append({"word": w, "seg": seg_str(pieces), "why": why_new})

    out = {
        "sample": len(sample),
        "seed": args.seed,
        "db": os.path.relpath(args.db, ROOT).replace("\\", "/"),
        "catalog_entries": len(cat),
        "publishable_before": before,
        "publishable_after": after,
        "blocked": len(blocked),
        "blocked_top20": blocked[:20],
    }
    if args.dump:
        out["rows"] = rows
    with open(args.out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    print(json.dumps({k: out[k] for k in out if k != "blocked_top20"}, ensure_ascii=False, indent=1))
    print("\n挡下前 20：")
    for b in blocked[:20]:
        print("  %-22s %-38s %s" % (b["word"], b["seg"], b["why"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
