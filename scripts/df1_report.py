"""df=1 词素清单与噪声比例（维护者 2026-12-01 要求）。

输出
  1. df=1 词素按类型计数、它们在已发布词里的覆盖比例；
  2. 最多 200 条明细（词形 / 类型 / df / 家族数 / 所属词），写 CSV + Markdown。

用法
  python scripts/df1_report.py [--limit 200]
"""
from __future__ import annotations

import argparse
import collections
import csv
import json
import os
import sqlite3

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(ROOT, "data", "db", "etymology.db")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=200)
    ap.add_argument("--out-dir", default=os.path.join(ROOT, "_work"))
    args = ap.parse_args()

    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row

    rows = [dict(r) for r in con.execute(
        """
        select e.id, e.type, e.form, e.family_count,
               json_extract(coalesce(e.extra_json,'{}'),'$.df') df,
               json_extract(coalesce(e.extra_json,'{}'),'$.source') src
        from entries e
        """
    )]
    df1 = [r for r in rows if r["df"] == 1]
    by_type = collections.Counter(r["type"] for r in df1)

    total_words = con.execute("select count(*) from words").fetchone()[0]
    auto_words = con.execute("select count(*) from words where added_by<>'seed'").fetchone()[0]

    # 含 ≥1 个 df=1 词素的已发布词
    hit = con.execute(
        """
        select count(distinct w.id) from words w
        join word_parts p on p.word_id = w.id
        join entries e on e.id = p.morpheme_id
        where json_extract(coalesce(e.extra_json,'{}'),'$.df') = 1
        """
    ).fetchone()[0]
    only_df1 = con.execute(
        """
        select count(*) from (
          select w.id from words w join word_parts p on p.word_id=w.id
          group by w.id
          having sum(case when json_extract(coalesce((select extra_json from entries e where e.id=p.morpheme_id),'{}'),'$.df') = 1 then 1 else 0 end) > 0
        )
        """
    ).fetchone()[0]

    detail = []
    for r in sorted(df1, key=lambda x: (-x["family_count"], x["type"], x["form"]))[: args.limit]:
        words = [x[0] for x in con.execute(
            "select w.word from word_parts p join words w on w.id=p.word_id where p.morpheme_id=? order by w.word limit 3",
            (r["id"],),
        )]
        detail.append({
            "form": r["form"],
            "type": r["type"],
            "df": r["df"],
            "family_count": r["family_count"],
            "words": words,
        })

    summary = {
        "total_entries": len(rows),
        "df1_entries": len(df1),
        "df1_by_type": dict(by_type),
        "df1_with_family": sum(1 for r in df1 if r["family_count"] > 0),
        "published_words": total_words,
        "pipeline_words": auto_words,
        "words_with_any_df1": hit,
        "words_with_any_df1_pct": round(100.0 * hit / max(auto_words, 1), 1),
        "detail_rows": len(detail),
    }

    os.makedirs(args.out_dir, exist_ok=True)
    csv_path = os.path.join(args.out_dir, "df1_morphemes.csv")
    with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["form", "type", "df", "family_count", "example_words"])
        for d in detail:
            w.writerow([d["form"], d["type"], d["df"], d["family_count"], " / ".join(d["words"])])

    md_path = os.path.join(args.out_dir, "df1_morphemes.md")
    with open(md_path, "w", encoding="utf-8", newline="\n") as f:
        f.write("# df=1 词素清单（%d 条，按家族数倒序）\n\n" % len(detail))
        f.write("| 词形 | 类型 | df | 家族数 | 所属词（前 3） |\n|---|---|---|---|---|\n")
        for d in detail:
            f.write("| %s | %s | %d | %d | %s |\n" % (
                d["form"], d["type"], d["df"], d["family_count"], " / ".join(d["words"])))

    print(json.dumps(summary, ensure_ascii=False, indent=1))
    print("csv:", os.path.relpath(csv_path, ROOT).replace("\\", "/"))
    print("md:", os.path.relpath(md_path, ROOT).replace("\\", "/"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
