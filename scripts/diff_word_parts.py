"""逐行比两版库的 word_parts / words，证明改动范围（DXK-68 回报用）。

默认按 (word_id, seq) 做键比较，逐列报差异：
  surface / start_pos / end_pos / kind / morpheme_id / 键集合
并把 (word, seq) 还原出来，便于人工核对。

用法：
  python scripts/diff_word_parts.py --old _work/db_before_retype.db --new data/db/etymology.db
  git show HEAD~1:data/db/etymology.db > _work/db_head.db
  python scripts/diff_word_parts.py --old _work/db_head.db --new data/db/etymology.db
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import sqlite3

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load(db: str) -> dict:
    con = sqlite3.connect(db)
    con.row_factory = sqlite3.Row
    parts = {}
    for r in con.execute(
        "select word_id, seq, morpheme_id, surface, start_pos, end_pos, kind from word_parts"
    ):
        parts[(r["word_id"], r["seq"])] = dict(r)
    words = {r[0]: r[1] for r in con.execute("select id, word from words")}
    counts = {
        "words": con.execute("select count(*) from words").fetchone()[0],
        "word_parts": con.execute("select count(*) from word_parts").fetchone()[0],
        "entries": con.execute("select count(*) from entries").fetchone()[0],
    }
    con.close()
    return {"parts": parts, "words": words, "counts": counts}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--old", required=True)
    ap.add_argument("--new", default=os.path.join(ROOT, "data", "db", "etymology.db"))
    ap.add_argument("--out", default=os.path.join(ROOT, "_work", "word_parts_diff.json"))
    ap.add_argument("--examples", type=int, default=10)
    args = ap.parse_args()

    old, new = load(args.old), load(args.new)
    ko, kn = set(old["parts"]), set(new["parts"])
    cols = ("surface", "start_pos", "end_pos", "kind", "morpheme_id")
    diff = {c: [] for c in cols}
    for k in ko & kn:
        for c in cols:
            if old["parts"][k][c] != new["parts"][k][c]:
                w = new["words"].get(k[0], "?")
                diff[c].append({"word": w, "seq": k[1],
                                "old": old["parts"][k][c], "new": new["parts"][k][c]})

    out = {
        "old": args.old,
        "new": args.new,
        "counts": {"old": old["counts"], "new": new["counts"]},
        "keys_only_in_old": sorted(old["words"].get(k[0], "?") for k in ko - kn),
        "keys_only_in_new": sorted(new["words"].get(k[0], "?") for k in kn - ko),
        "changed_rows": sorted({(d["word"], d["seq"]) for c in cols for d in diff[c]}),
        "by_column": {c: len(diff[c]) for c in cols},
        "words_added": sorted(set(new["words"].values()) - set(old["words"].values())),
        "words_removed": sorted(set(old["words"].values()) - set(new["words"].values())),
        "examples": {c: diff[c][:args.examples] for c in cols},
    }
    with open(args.out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)

    print(json.dumps({k: out[k] for k in ("counts", "by_column", "words_added", "words_removed")},
                     ensure_ascii=False, indent=1))
    print("键集合：旧独有 %d，新独有 %d" % (len(out["keys_only_in_old"]), len(out["keys_only_in_new"])))
    print("变化行数 %d" % len(out["changed_rows"]))
    for c in cols:
        if out["examples"][c]:
            print("  %-12s %s" % (c, out["examples"][c][:3]))
    ok = (not out["keys_only_in_old"] and not out["keys_only_in_new"]
          and not out["words_added"] and not out["words_removed"]
          and out["by_column"]["surface"] == 0 and out["by_column"]["start_pos"] == 0
          and out["by_column"]["end_pos"] == 0)
    print("\n切分（表面串与位置）零变化：%s" % ("是" if ok else "否"))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
