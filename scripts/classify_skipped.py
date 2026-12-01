"""把 affix_reattach_skipped.json 的 964 条按结构重分类（DXK-74 复查）。

三类的判定顺序（与巡检口径一致）：
  1. other_root      另有 root 部件（不在候选里）→ root 本来就对，永久免挂；
  2. head_central    候选包含末位部件 → 中心语在 root 位，免挂；
  3. not_final_cut   候选不在末位且没有别的 root → 贪心切分残段，转切分质量清单。

只写 _work 与 data/reports，不动库。
"""
from __future__ import annotations

import collections
import json
import os
import sqlite3

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(ROOT, "data", "db", "etymology.db")
SKIP = os.path.join(ROOT, "_work", "affix_reattach_skipped.json")
OUT = os.path.join(ROOT, "data", "reports", "affix_reattach_classified.json")
SEQ_OUT = os.path.join(ROOT, "data", "reports", "segmentation_quality.json")


def main() -> int:
    sk = json.load(open(SKIP, encoding="utf-8"))["words"]
    con = sqlite3.connect(DB, timeout=60)
    con.row_factory = sqlite3.Row
    parts: dict[int, list] = collections.defaultdict(list)
    for r in con.execute("select word_id,seq,surface,kind,morpheme_id from word_parts order by word_id,seq"):
        parts[r["word_id"]].append({"seq": r["seq"], "surface": r["surface"],
                                    "kind": r["kind"], "id": r["morpheme_id"]})
    wid = {str(r[0]).lower(): r[1] for r in con.execute("select word,id from words")}
    con.close()

    rows = []
    for row in sk:
        w = row["word"]
        ps = parts.get(wid.get(w), [])
        cands = [(c[0], c[1]) for c in row["cands"]]
        cand_surfs = {c[0] for c in cands}
        last_seq = max((p["seq"] for p in ps), default=-1)
        cand_seqs = [p["seq"] for p in ps if p["surface"] in cand_surfs and p["kind"] == "root"]
        other_root = [p for p in ps if p["kind"] == "root" and p["surface"] not in cand_surfs]
        if other_root:
            cat, reason = "other_root", "另有 root 部件，root 本来正确，免挂"
        elif any(s == last_seq for s in cand_seqs):
            cat, reason = "head_central", "候选是末位中心语，root 正确，免挂"
        else:
            cat, reason = "not_final_cut", "候选不在末位且无其它 root：贪心切分残段，转切分质量清单"
        rows.append({"word": w, "category": cat, "reason": reason,
                     "parts": [(p["surface"], p["kind"]) for p in ps],
                     "candidates": cands,
                     "other_root": [(p["surface"], p["kind"]) for p in other_root]})
    counts = collections.Counter(r["category"] for r in rows)
    out = {"total": len(rows), "counts": dict(counts), "words": rows}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8", newline="\n") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    seq = [r for r in rows if r["category"] == "not_final_cut"]
    with open(SEQ_OUT, "w", encoding="utf-8", newline="\n") as f:
        json.dump({"count": len(seq),
                   "note": "贪心切分残段（m/c/se/poly 等），不是挂载问题；只出清单，不动库",
                   "words": seq}, f, ensure_ascii=False, indent=2)
    print(json.dumps({"total": len(rows), "counts": dict(counts)}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
