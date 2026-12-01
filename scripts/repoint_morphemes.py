"""morpheme_id 重指向（DXK-67，维护者 2026-12-01）：只改指针，不动 surface 与位置。

规则
  - 只处理 kind ∈ {prefix, root, suffix} 且 morpheme_id 非空的 word_parts 行；
  - 按 (归一后的 form, type) 在 entries 里定位；
  - 唯一命中才改；一对多（同形同类型有多条）跳过并计数；多对一（多个 surface 指向同一条目）单独计数。

用法
  python scripts/repoint_morphemes.py --dry-run
  python scripts/repoint_morphemes.py --apply
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import re
import shutil
import sqlite3
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(ROOT, "data", "db", "etymology.db")
BACKUP_DIR = os.path.join(ROOT, "_work", "backups")


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def norm(form: str) -> str:
    s = str(form or "").strip().lower().strip("-")
    m = re.match(r"[^\W\d_]+", s)
    return m.group(0) if m else ""


def backup_db() -> str:
    os.makedirs(BACKUP_DIR, exist_ok=True)
    dst = os.path.join(BACKUP_DIR, "etymology.db.bak-" + datetime.now().strftime("%Y%m%d-%H%M%S"))
    shutil.copy2(DB, dst)
    return dst


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--out", default=os.path.join(ROOT, "_work", "repoint.json"))
    args = ap.parse_args()
    if not (args.apply or args.dry_run):
        args.dry_run = True

    con = sqlite3.connect(DB, timeout=30)
    con.row_factory = sqlite3.Row

    idx: dict[tuple[str, str], list[str]] = collections.defaultdict(list)
    for r in con.execute("select id, type, form from entries"):
        b = norm(r["form"])
        if b:
            idx[(b, r["type"])].append(r["id"])

    rows = [dict(r) for r in con.execute(
        "select word_id, seq, morpheme_id, surface, kind from word_parts "
        "where morpheme_id is not null and kind in ('prefix','root','suffix')"
    )]

    changes = []
    one_to_many = collections.Counter()
    no_target = collections.Counter()
    for r in rows:
        key = (norm(r["surface"]), r["kind"])
        cand = idx.get(key, [])
        if len(cand) == 0:
            no_target[key] += 1
            continue
        if len(cand) > 1:
            one_to_many[key] += 1
            continue
        if cand[0] != r["morpheme_id"]:
            changes.append({"word_id": r["word_id"], "seq": r["seq"], "surface": r["surface"],
                            "kind": r["kind"], "old": r["morpheme_id"], "new": cand[0]})

    # 多对一：多个不同 surface 归到同一个目标条目
    target_surfaces = collections.defaultdict(set)
    for r in rows:
        cand = idx.get((norm(r["surface"]), r["kind"]), [])
        if len(cand) == 1:
            target_surfaces[cand[0]].add(r["surface"])
    many_to_one = {k: sorted(v) for k, v in target_surfaces.items() if len(v) > 1}

    report = {
        "rows_scanned": len(rows),
        "changed": len(changes),
        "changed_sample": changes[:15],
        "one_to_many_keys": len(one_to_many),
        "one_to_many_rows": sum(one_to_many.values()),
        "one_to_many_detail": [{"surface": k[0], "kind": k[1], "rows": v} for k, v in one_to_many.most_common(10)],
        "no_target_keys": len(no_target),
        "no_target_rows": sum(no_target.values()),
        "many_to_one_entries": len(many_to_one),
        "many_to_one_detail": [{"entry": k, "surfaces": v} for k, v in list(many_to_one.items())[:10]],
    }

    if args.apply and changes:
        report["backup"] = os.path.relpath(backup_db(), ROOT).replace("\\", "/")
        ts = now()
        for c in changes:
            con.execute("update word_parts set morpheme_id=? where word_id=? and seq=?",
                        (c["new"], c["word_id"], c["seq"]))
            con.execute(
                "insert into admin_log(action,target,detail,created_at) values(?,?,?,?)",
                ("word_parts.repoint", "word_parts#%d/%d" % (c["word_id"], c["seq"]),
                 "%s (%s): %s -> %s" % (c["surface"], c["kind"], c["old"], c["new"]), ts),
            )
        con.commit()
        report["rows_after_check"] = con.execute(
            "select count(*) from word_parts where morpheme_id is not null and kind in ('prefix','root','suffix')"
        ).fetchone()[0]

    con.close()
    with open(args.out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print(json.dumps({k: report[k] for k in report if not k.endswith("_detail") and k != "changed_sample"},
                     ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
