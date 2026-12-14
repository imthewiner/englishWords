"""重算 entries.family_count（词族计数是缓存，真值是 word_parts）。

用法：
  python scripts/repair_family_counts.py            # 只报告差异
  python scripts/repair_family_counts.py --apply    # 写回数据库

背景：family_count 由发布/切分流程顺手更新，历史上部分批次漏更，导致
词素页显示「29 词」而实际切分只有 25 词。关系图接口不依赖这个缓存，
但卡片与条目页会用到，故提供此一次性校准脚本（幂等）。
"""
from __future__ import annotations

import os
import sqlite3
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(ROOT, "data", "db", "etymology.db")


def main() -> None:
    apply = "--apply" in sys.argv
    con = sqlite3.connect(DB)
    rows = con.execute(
        """
        select e.id, coalesce(e.family_count, 0) as cached,
               (select count(distinct p.word_id) from word_parts p where p.morpheme_id = e.id) as actual
        from entries e
        """
    ).fetchall()
    diff = [(i, c, a) for i, c, a in rows if c != a]
    print(f"检查 {len(rows)} 条词素，family_count 与 word_parts 不一致 {len(diff)} 条")
    for i, c, a in sorted(diff, key=lambda x: -abs(x[2] - x[1]))[:15]:
        print(f"  {i}: 记录 {c} -> 实际 {a}")
    if not diff:
        con.close()
        return
    if not apply:
        print("这是 dry-run；确认后加 --apply 写回。")
        con.close()
        return
    con.executemany(
        "update entries set family_count=? where id=?",
        [(a, i) for i, _c, a in diff],
    )
    con.commit()
    left = con.execute(
        """
        select count(*) from (
          select e.id from entries e
          where coalesce(e.family_count, 0) !=
                (select count(distinct p.word_id) from word_parts p where p.morpheme_id = e.id)
        )
        """
    ).fetchone()[0]
    con.close()
    print(f"已写回 {len(diff)} 条，剩余不一致 {left} 条")


if __name__ == "__main__":
    main()
