"""清理本轮新建但从未被引用的角色条目（DXK-74 ② 收尾）。

只删 source=dxk74_role_entry 且 word_parts 无引用的条目；删除前做依赖检查并记 admin_log。
原因：角色条目在重建循环里是预创建的，部分词后来被跳过，留下无引用条目会污染 DP catalog
（如 prop.prefix 会让 props 切成 prop-|s 而丢 root）。

用法：python scripts/prune_unused_roles.py --apply
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(ROOT, "data", "db", "etymology.db")
BACKUP_DIR = os.path.join(ROOT, "_work", "backups")


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--db", default=DB)
    args = ap.parse_args()
    if not (args.apply or args.dry_run):
        args.dry_run = True

    con = sqlite3.connect(args.db, timeout=60)
    con.row_factory = sqlite3.Row
    rows = list(con.execute(
        "select e.id,e.type,e.form from entries e "
        "where json_extract(e.extra_json,'$.source')='dxk74_role_entry' "
        "and not exists(select 1 from word_parts p where p.morpheme_id=e.id)"))
    out = {"dry_run": not args.apply, "unused": len(rows),
           "sample": [r["id"] for r in rows[:30]]}

    if args.apply and rows:
        os.makedirs(BACKUP_DIR, exist_ok=True)
        bak = os.path.join(BACKUP_DIR, "etymology.db.bak-" + datetime.now().strftime("%Y%m%d-%H%M%S") + "-pre-prune-roles")
        shutil.copy2(args.db, bak)
        out["backup"] = os.path.relpath(bak, ROOT).replace("\\", "/")
        ts = now()
        for r in rows:
            dep = con.execute("select count(*) from word_parts where morpheme_id=?", (r["id"],)).fetchone()[0]
            if dep:
                continue
            con.execute("delete from entries where id=?", (r["id"],))
            con.execute(
                "insert into admin_log(action,target,detail,created_at) values(?,?,?,?)",
                ("entries.prune_unused_role", "entries#%s" % r["id"],
                 "%s(%s) 无引用，删除（依赖检查 0）" % (r["form"], r["type"]), ts))
        con.commit()
        out["deleted"] = len(rows)
        out["entries_after"] = con.execute("select count(*) from entries").fetchone()[0]
    con.close()
    print(json.dumps({k: out[k] for k in ("dry_run", "unused", "deleted", "entries_after") if k in out},
                     ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
