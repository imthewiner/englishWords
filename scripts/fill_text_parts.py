"""DXK-74 I 阶段 任务2：从词源原文的构词式补缺失部件（provenance=text_expression）。

依据（DXK-74 描述）：
  1) 从 etymology_en 抽「X + Y」式拆写与连字符词素，逐个与 entries 比对；
  2) 缺的部件按第 9 节建条，记 provenance=text_expression；
  3) 长度 >= 2、只收字母；类型按证据：
       - kaikki 词缀白名单（prefix/suffix）优先；
       - master.txt 整词一律 root（DXK-68 定论，避免假词缀）；
       - 其余按位置 root（保证 >=1 root）。

只读默认；--apply 写入 entries 并逐条记 admin_log。

用法：
  python scripts/fill_text_parts.py --dry-run
  python scripts/fill_text_parts.py --apply
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import re
import sqlite3
import sys
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import pool_digest as PD  # noqa: E402

DB = os.path.join(ROOT, "data", "db", "etymology.db")


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=DB)
    ap.add_argument("--min-freq", type=int, default=1)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--plan", default=os.path.join(ROOT, "_work", "i_no_morpheme.json"))
    ap.add_argument("--out", default=os.path.join(ROOT, "_work", "i_fill.json"))
    args = ap.parse_args()

    plan = json.load(open(args.plan, encoding="utf-8"))["plan"]
    con = sqlite3.connect(args.db, timeout=60)
    used_ids = {str(r[0]) for r in con.execute("select id from entries")}
    existing = {(str(r[0]), str(r[1])) for r in con.execute("select lower(form), type from entries")}
    con.close()

    todo: list[dict] = []
    skipped = collections.Counter()
    for p in plan:
        if p["df"] < args.min_freq:
            skipped["频次不足"] += 1
            continue
        f, t = p["form"], p["type"]
        if (f, t) in existing:
            skipped["已存在同型"] += 1
            continue
        eid = f if f not in used_ids else "%s.%s" % (f, t)
        if eid in used_ids:
            skipped["id 冲突"] += 1
            continue
        used_ids.add(eid)
        todo.append({**p, "id": eid})

    out = {
        "generated_at": now(),
        "db": os.path.relpath(args.db, ROOT).replace("\\", "/"),
        "plan_count": len(plan),
        "min_freq": args.min_freq,
        "to_create": len(todo),
        "by_type": dict(collections.Counter(p["type"] for p in todo)),
        "by_rule": dict(collections.Counter(p["type_rule"] for p in todo)),
        "skipped": dict(skipped),
        "create": todo,
    }
    if args.apply and todo:
        ts = now()
        con = sqlite3.connect(args.db, timeout=60)
        try:
            for p in todo:
                extra = {
                    "source": "dxk74_text_parts",
                    "df": p["df"],
                    "provenance": p["provenance"],
                    "positions": p["positions"],
                    "type_rule": p["type_rule"],
                    "evidence": p["evidence"],
                    "examples": p["examples"],
                }
                con.execute(
                    "insert into entries(id,type,form,display,meaning_zh,meaning_en,language,etymon,"
                    "uncertain,extra_json,family_count,status,updated_at) "
                    "values(?,?,?,?,'','','',null,0,?,0,'published',?)",
                    (p["id"], p["type"], p["form"], p["form"],
                     json.dumps(extra, ensure_ascii=False), ts),
                )
            # 汇总一条，明细按批次抽样（避免 6k 条 admin_log 噪声）
            con.execute(
                "insert into admin_log(action,target,detail,created_at) values(?,?,?,?)",
                ("entries.dxk74_text_parts", "entries#batch",
                 "新增 %d 条，provenance=text_expression；by_type=%s；by_rule=%s"
                 % (len(todo), json.dumps(out["by_type"], ensure_ascii=False),
                    json.dumps(out["by_rule"], ensure_ascii=False)), ts),
            )
            for p in todo[:20]:
                con.execute(
                    "insert into admin_log(action,target,detail,created_at) values(?,?,?,?)",
                    ("entries.dxk74_text_parts", "entries#%s" % p["id"],
                     "%s(%s) df=%d rule=%s provenance=%s" %
                     (p["form"], p["type"], p["df"], p["type_rule"], p["provenance"]), ts),
                )
            con.commit()
        finally:
            con.close()
        out["entries_added"] = len(todo)
        con2 = sqlite3.connect(args.db)
        out["entries_after"] = con2.execute("select count(*) from entries").fetchone()[0]
        con2.close()

    with open(args.out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    print(json.dumps({k: out[k] for k in
                      ("plan_count", "to_create", "by_type", "by_rule", "skipped",
                       "entries_added", "entries_after") if k in out},
                     ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
