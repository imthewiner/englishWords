"""补角色条目 + 修 sgraffito（DXK-67，维护者 2026-12-01 复核要求）。

1. 补 5 个「同形只有另一个角色」的条目：
     a(prefix) 75 / gram(root) 39 / meter(root) 33 / al(prefix) 5 / mon(root) 3
2. sgraffito 的 s 被标成 suffix 却落在词首，改成 prefix（只动这一行的 kind 与 morpheme_id，
   切分与位置不变）。
3. 全部记 admin_log。

用法
  python scripts/backfill_roles.py --dry-run
  python scripts/backfill_roles.py --apply
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sqlite3
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(ROOT, "data", "db", "etymology.db")
BACKUP_DIR = os.path.join(ROOT, "_work", "backups")

# (surface, type, id) —— id 已被同形其它类型占用，用 <form>.<type> 形式
ROLES = [
    ("a", "prefix"),
    ("gram", "root"),
    ("meter", "root"),
    ("al", "prefix"),
    ("mon", "root"),
    ("s", "prefix"),   # sgraffito 需要
]


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def backup_db() -> str:
    os.makedirs(BACKUP_DIR, exist_ok=True)
    dst = os.path.join(BACKUP_DIR, "etymology.db.bak-" + datetime.now().strftime("%Y%m%d-%H%M%S"))
    shutil.copy2(DB, dst)
    return dst


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--out", default=os.path.join(ROOT, "_work", "backfill_roles.json"))
    args = ap.parse_args()
    if not (args.apply or args.dry_run):
        args.dry_run = True

    con = sqlite3.connect(DB, timeout=30)
    con.row_factory = sqlite3.Row
    ts = now()

    plan_create = []
    used = {i for (i,) in con.execute("select id from entries")}
    for form, typ in ROLES:
        exists = con.execute(
            "select 1 from entries where lower(trim(form,'-'))=? and type=?", (form, typ)).fetchone()
        if exists:
            continue
        df = con.execute(
            "select count(*) from word_parts where surface=? and kind=?", (form, typ)).fetchone()[0]
        if form == "s" and typ == "prefix":
            df = max(df, 1)  # sgraffito 这一行随后会改成 prefix
        eid = form if form not in used else "%s.%s" % (form, typ)
        used.add(eid)
        plan_create.append({"id": eid, "form": form, "type": typ, "df": df})

    # sgraffito
    sg = con.execute("select id from words where word='sgraffito'").fetchone()
    plan_fix = []
    if sg:
        for p in con.execute(
            "select seq,morpheme_id,surface,start_pos,end_pos,kind from word_parts where word_id=? order by seq",
            (sg["id"],),
        ):
            if p["surface"] == "s" and p["kind"] == "suffix" and p["start_pos"] == 0:
                plan_fix.append({"seq": p["seq"], "surface": p["surface"], "from": "suffix", "to": "prefix",
                                 "new_mid": "s.prefix"})

    report = {"create": plan_create, "sgraffito_fix": plan_fix}
    if args.apply:
        report["backup"] = os.path.relpath(backup_db(), ROOT).replace("\\", "/")
        for e in plan_create:
            con.execute(
                "insert into entries(id,type,form,display,meaning_zh,meaning_en,language,etymon,"
                "uncertain,extra_json,family_count,status,updated_at) "
                "values(?,?,?,?,'','','',null,0,?,0,'published',?)",
                (e["id"], e["type"], e["form"], e["form"],
                 json.dumps({"source": "role_backfill", "df": e["df"], "provenance": "template"},
                            ensure_ascii=False), ts),
            )
            con.execute(
                "insert into admin_log(action,target,detail,created_at) values(?,?,?,?)",
                ("entries.role_backfill", "entries#%s" % e["id"],
                 "%s (%s) df=%d，补同形缺角色" % (e["form"], e["type"], e["df"]), ts),
            )
        for f in plan_fix:
            con.execute(
                "update word_parts set kind=?, morpheme_id=? where word_id=? and seq=?",
                (f["to"], f["new_mid"], sg["id"], f["seq"]),
            )
            con.execute(
                "insert into admin_log(action,target,detail,created_at) values(?,?,?,?)",
                ("words.fix_part_kind", "sgraffito", "s: suffix@0 -> prefix@0（切分与位置不变）", ts),
            )
        # 同步 research.morphemes_json（只改 type 与 id，不动 surface 顺序）
        row = con.execute("select id, coalesce(morphemes_json,'[]') mj from research where word='sgraffito'").fetchone()
        if row:
            mj = json.loads(row["mj"] or "[]")
            for p in mj:
                if p.get("surface") == "s" and p.get("type") == "suffix":
                    p["type"] = "prefix"
                    p["id"] = "s.prefix"
            con.execute("update research set morphemes_json=?, updated_at=? where id=?",
                        (json.dumps(mj, ensure_ascii=False), ts, row["id"]))
        # family_count
        for e in plan_create:
            con.execute(
                "update entries set family_count=(select count(distinct word_id) from word_parts where morpheme_id=entries.id) where id=?",
                (e["id"],),
            )
        con.commit()
        report["entries_after"] = con.execute("select count(*) from entries").fetchone()[0]

    con.close()
    with open(args.out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print(json.dumps({k: report[k] for k in report}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
