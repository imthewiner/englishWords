"""撤本轮最后 25 条复合词（DXK-74 复查收尾）。

口径（2026-12-01 巡检）：
  - 本轮（word id > 12,498）已发布的英语 compound 模板命中；
  - 加严格双自由词：切分恰好 2 部件、两部件都在 master、原文构词式为裸写且无 compound 模板
    （bloodstained / bloodsucking / boilerplate）；
  - 撤前核 added_by <> 'seed'；撤后 research 退回 draft，note=compound_not_root_family，逐条记 admin_log。

输出 data/reports/compound_rollback_final.json。

用法：python scripts/rollback_final_compounds.py --apply
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import re
import shutil
import sqlite3
import sys
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
from cleanup_entry_types import expr_roles, norm  # noqa: E402

DB = os.path.join(ROOT, "data", "db", "etymology.db")
MASTER = os.path.join(ROOT, "data", "wordlists", "master.txt")
COMP = os.path.join(ROOT, "_work", "compound_words.json")
BACKUP_DIR = os.path.join(ROOT, "_work", "backups")
OUT = os.path.join(ROOT, "data", "reports", "compound_rollback_final.json")
CUTOFF = 12498
STRICT = ["bloodstained", "bloodsucking", "boilerplate"]


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    if not (args.apply or args.dry_run):
        args.dry_run = True

    master = {l.strip().lower() for l in open(MASTER, encoding="utf-8", errors="replace") if l.strip()}
    comp = json.load(open(COMP, encoding="utf-8"))["words"]
    en = {w for w, i in comp.items() if "en" in (i.get("langs") or [])}
    con = sqlite3.connect(DB, timeout=60)
    con.row_factory = sqlite3.Row
    notes = {str(r[0]).lower(): (r[1] or "") for r in con.execute("select word,note from research")}
    split_path = os.path.join(ROOT, "_work", "rollback_split.json")
    old_restored = set(json.load(open(split_path, encoding="utf-8"))["old"]) if os.path.exists(split_path) else set()
    pub = {str(r[0]).lower(): r[1:] for r in con.execute("select word,id,added_by from words")}
    etym = {str(r[0]).lower(): (r[1] or "") for r in con.execute(
        "select word,etymology_en from research")}

    targets = []
    skipped = collections.Counter()
    for w, (wid, added_by) in pub.items():
        if wid <= CUTOFF or w in old_restored:
            continue
        if w in en:
            targets.append({"word": w, "word_id": wid, "kind": "compound_template"})
        elif w in STRICT:
            targets.append({"word": w, "word_id": wid, "kind": "strict_two_free_words"})
    for t in targets:
        if pub[t["word"]][1] == "seed":
            skipped["seed"] += 1
    targets = [t for t in targets if pub[t["word"]][1] != "seed"]

    out = {"generated_at": now(), "dry_run": not args.apply,
           "targets": len(targets),
           "by_kind": dict(collections.Counter(t["kind"] for t in targets)),
           "words": [t["word"] for t in targets], "skipped": dict(skipped)}

    if args.apply and targets:
        os.makedirs(BACKUP_DIR, exist_ok=True)
        bak = os.path.join(BACKUP_DIR, "etymology.db.bak-" + datetime.now().strftime("%Y%m%d-%H%M%S") + "-pre-final-rollback")
        shutil.copy2(DB, bak)
        out["backup"] = os.path.relpath(bak, ROOT).replace("\\", "/")
        ts = now()
        for t in targets:
            wid = t["word_id"]
            con.execute("delete from word_parts where word_id=?", (wid,))
            con.execute("delete from words where id=?", (wid,))
            con.execute(
                "update research set status='draft', "
                "note = coalesce(nullif(note,''),'') || ?, updated_at=? where word=?",
                (" | note=compound_not_root_family", ts, t["word"]))
            con.execute(
                "insert into admin_log(action,target,detail,created_at) values(?,?,?,?)",
                ("words.rollback_compound", "words#%s" % wid,
                 "%s | kind=%s | note=compound_not_root_family" % (t["word"], t["kind"]), ts))
        con.execute(
            "insert into admin_log(action,target,detail,created_at) values(?,?,?,?)",
            ("words.rollback_compound", "batch",
             "本轮末批回滚 %d 条（模板 %d / 严格双自由词 %d）；words %d→%d"
             % (len(targets), out["by_kind"].get("compound_template", 0),
                out["by_kind"].get("strict_two_free_words", 0),
                len(pub), len(pub) - len(targets)), ts))
        con.commit()
        out["rolled_back"] = len(targets)
        out["words_after"] = con.execute("select count(*) from words").fetchone()[0]
        # 复核：现存模板命中 / 本轮模板命中
        con2 = con
        pub2 = {str(r[0]).lower(): r[1] for r in con2.execute("select word,id from words")}
        out["template_hits_after"] = len([w for w in pub2 if w in en])
        out["this_round_compound_after"] = len([w for w in pub2 if pub2[w] > CUTOFF and w in en])
        out["admin_rows_total"] = con2.execute(
            "select count(*) from admin_log where action='words.rollback_compound'").fetchone()[0]

    con.close()
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8", newline="\n") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    print(json.dumps({k: out[k] for k in
                      ("dry_run", "targets", "by_kind", "skipped", "rolled_back", "words_after",
                       "template_hits_after", "this_round_compound_after", "admin_rows_total")
                      if k in out}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
