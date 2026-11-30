"""清理 seed 证据里的 Wiktionary「Etymology tree」导航碎片。

只删除模板导航 token，不增删任何真正的词源叙述。
"""
from __future__ import annotations

import os
import re
import sqlite3
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

DB = os.path.join(ROOT, "data", "db", "etymology.db")
MARK = re.compile(
    r"\b(From|Borrowed from|Inherited from|Via|Ultimately from|Compound of|Blend of|Calque of|Clipping of|Back-formation from|Unknown|Uncertain)\b"
)


def strip_tree(q: str) -> str:
    q = re.sub(r"Etymology tree", " ", q)
    m = MARK.search(q)
    if m and m.start() > 8:
        q = q[m.start():]
    q = re.sub(r"[ \t]+", " ", q)
    q = re.sub(r"\n+", "\n", q)
    return q.strip()


def main() -> None:
    con = sqlite3.connect(DB)
    rows = con.execute("select id,entry_id,quote from evidence where quote like '%Etymology tree%'").fetchall()
    changed = 0
    for rid, entry, quote in rows:
        new = strip_tree(quote or "")
        if len(new) >= 40 and new != quote:
            con.execute(
                "update evidence set quote=?, updated_at=datetime('now','localtime') where id=?",
                (new, rid),
            )
            con.execute(
                "insert into admin_log(action,target,detail,created_at) values(?,?,?,datetime('now','localtime'))",
                ("source.clean", f"evidence#{rid}", f"{entry}: 去除 Etymology tree 导航碎片"),
            )
            changed += 1
    con.commit()
    print(f"tree evidence: {len(rows)}, cleaned: {changed}")
    con.close()


if __name__ == "__main__":
    main()
