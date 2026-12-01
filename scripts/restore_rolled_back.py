"""恢复被 compound 名单误撤的词（DXK-74 复核）。

两类：
  1. 上一轮回滚的 430 条里，word_id <= pre-round 上限的 404 条属「早期已发布」，
     按边界本不该撤 → 恢复；
  2. 78 条词缀型（handful=hand+ful、atonement=atone+ment）虽命中 compound 模板，
     但实际切分是派生，按复核结论恢复（其中 20 条是本轮新词）。

数据来源：research.morphemes_json（回滚只改 status/note，未删切分）。
恢复时按当前 entries 重新解析 morpheme_id；解析不到则跳过并记录。

用法：python scripts/restore_rolled_back.py --apply
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import shutil
import sqlite3
import sys
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(ROOT, "data", "db", "etymology.db")
SPLIT = os.path.join(ROOT, "_work", "rollback_split.json")
BACKUP_DIR = os.path.join(ROOT, "_work", "backups")


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    if not (args.apply or args.dry_run):
        args.dry_run = True

    sp = json.load(open(SPLIT, encoding="utf-8"))
    targets = sorted(set(sp["old"]) | set(sp["affix_shaped"]))
    con = sqlite3.connect(DB, timeout=60)
    con.row_factory = sqlite3.Row
    entries = collections.defaultdict(set)
    id_of = {}
    for r in con.execute("select id,type,form from entries"):
        import re
        b = re.sub(r"[^a-z]", "", str(r["form"]).strip().strip("-").lower())
        if b:
            entries[b].add(r["type"])
            id_of.setdefault((b, r["type"]), r["id"])
    existing = {str(r[0]).lower() for r in con.execute("select word from words")}

    plan = []
    skipped = collections.Counter()
    for w in targets:
        if w in existing:
            skipped["已在 words"] += 1
            continue
        r = con.execute("select id,pos,gloss_zh,source_url,status,morphemes_json,root_id from research where word=?",
                        (w,)).fetchone()
        if not r or not (r["morphemes_json"] or "").strip():
            skipped["无 research/无切分"] += 1
            continue
        try:
            parts = json.loads(r["morphemes_json"])
        except Exception:
            skipped["切分非法"] += 1
            continue
        fixed = []
        ok = True
        for p in parts:
            b = str(p.get("surface", "")).strip().lower()
            import re
            b = re.sub(r"[^a-z]", "", b)
            typ = p.get("type")
            if typ not in entries.get(b, set()):
                # 该类型没有条目：退回该 form 的任一类型，保持 kind 与条目一致
                if not entries.get(b):
                    ok = False
                    break
                typ = next(iter(entries[b]))
            fixed.append({"surface": p["surface"], "type": typ, "id": id_of[(b, typ)]})
        if not ok or not any(p["type"] == "root" for p in fixed):
            skipped["条目缺失/无 root"] += 1
            continue
        root_id = max((p for p in fixed if p["type"] == "root"), key=lambda x: len(x["surface"]))["id"]
        plan.append({"word": w, "parts": fixed, "root_id": root_id,
                     "pos": r["pos"] or "", "gloss": r["gloss_zh"] or "", "src": r["source_url"] or "",
                     "reason": "pre_round_boundary" if w in set(sp["old"]) else "affix_shaped"})

    out = {"generated_at": now(), "dry_run": not args.apply, "targets": len(targets),
           "planned": len(plan), "skipped": dict(skipped),
           "by_reason": dict(collections.Counter(p["reason"] for p in plan)),
           "samples": [p["word"] for p in plan[:20]]}

    if args.apply and plan:
        os.makedirs(BACKUP_DIR, exist_ok=True)
        bak = os.path.join(BACKUP_DIR, "etymology.db.bak-" + datetime.now().strftime("%Y%m%d-%H%M%S") + "-pre-restore")
        shutil.copy2(DB, bak)
        out["backup"] = os.path.relpath(bak, ROOT).replace("\\", "/")
        ts = now()
        for p in plan:
            cur = con.execute(
                "insert into words(word,pos,gloss_zh,root_id,status,source_url,added_by,updated_at) "
                "values(?,?,?,?,'published',?,'auto_approve',?)",
                (p["word"], p["pos"], p["gloss"], p["root_id"], p["src"], ts))
            wid = cur.lastrowid
            pos_i = 0
            for seq, piece in enumerate(p["parts"]):
                con.execute(
                    "insert into word_parts(word_id,seq,morpheme_id,surface,start_pos,end_pos,kind) "
                    "values(?,?,?,?,?,?,?)",
                    (wid, seq, piece["id"], piece["surface"], pos_i,
                     pos_i + len(piece["surface"]), piece["type"]))
                pos_i += len(piece["surface"])
            con.execute(
                "update research set status='published', note=coalesce(nullif(note,''),'') || ?, updated_at=? where word=?",
                (" | restored=%s" % p["reason"], ts, p["word"]))
            con.execute(
                "insert into admin_log(action,target,detail,created_at) values(?,?,?,?)",
                ("words.restore_rolled_back", "words#%s" % wid,
                 "%s | reason=%s | parts=%s" % (p["word"], p["reason"],
                                                " + ".join(x["surface"] for x in p["parts"])), ts))
        con.commit()
        out["restored"] = len(plan)
        out["words_after"] = con.execute("select count(*) from words").fetchone()[0]
    con.close()
    outp = os.path.join(ROOT, "data", "reports", "restore_rolled_back.json")
    os.makedirs(os.path.dirname(outp), exist_ok=True)
    with open(outp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    print(json.dumps({k: out[k] for k in ("dry_run", "targets", "planned", "skipped", "by_reason",
                                          "restored", "words_after") if k in out}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
