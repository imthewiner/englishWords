"""恢复 11 条被旧复合判据误杀的词（DXK-74 收口）。

名单与理由（巡检 2026-12-02）：构词式写的是词缀，不是自由词复合：
  retrograde retro-+-grade、cranberry cran-+berry、hippodrome hippo-+-drome、
  amniocentesis amnio-+-centesis、alphanumerical、arccotangent、arccosecant、
  nymphomaniac、parvovirus、servomechanism、methyltestosterone。

恢复规则：
  - 用构词式连字符定角色；角色条目不存在时保留原类型；
  - 恢复后必须拼接全等且 ≥1 root（全部件都是词缀时保留末位为 root）；
  - research 回 published，逐条记 admin_log。

用法：python scripts/restore_eleven.py --apply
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
BACKUP_DIR = os.path.join(ROOT, "_work", "backups")
OUT = os.path.join(ROOT, "data", "reports", "restore_eleven.json")

WORDS = [
    "retrograde", "cranberry", "amniocentesis", "alphanumerical", "arccotangent",
    "arccosecant", "nymphomaniac", "hippodrome", "parvovirus", "servomechanism",
    "methyltestosterone",
]


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    if not (args.apply or args.dry_run):
        args.dry_run = True

    con = sqlite3.connect(DB, timeout=60)
    con.row_factory = sqlite3.Row
    entries: dict[str, dict[str, str]] = collections.defaultdict(dict)
    for r in con.execute("select id,type,form,coalesce(extra_json,'') x from entries"):
        forms = [str(r["form"])]
        try:
            forms += [str(v) for v in json.loads(r["x"] or "{}").get("variants", []) or []]
        except Exception:
            pass
        for f in forms:
            b = norm(f)
            if b:
                entries[b].setdefault(r["type"], r["id"])

    plan = []
    skipped = collections.Counter()
    for w in WORDS:
        r = con.execute("select id,pos,gloss_zh,source_url,status,morphemes_json from research where word=?",
                        (w,)).fetchone()
        if not r or not (r["morphemes_json"] or "").strip():
            skipped["无切分"] += 1
            continue
        if con.execute("select 1 from words where word=?", (w,)).fetchone():
            skipped["已在 words"] += 1
            continue
        parts = json.loads(r["morphemes_json"])
        ety = con.execute("select etymology_en from research where word=?", (w,)).fetchone()[0] or ""
        roles = {k: v for k, v in expr_roles(ety, w).items() if v in ("prefix", "suffix")}
        fixed = []
        for p in parts:
            f = norm(p.get("surface", ""))
            cur = p.get("type", "root")
            want = roles.get(f, cur)
            eid = entries.get(f, {}).get(want)
            if eid is None:
                want = cur if entries.get(f, {}).get(cur) else next(iter(entries.get(f, {}) or {}), None)
                eid = entries.get(f, {}).get(want) if want else None
            if eid is None:
                fixed = []
                break
            fixed.append({"surface": p["surface"], "type": want, "id": eid})
        if not fixed or "".join(x["surface"] for x in fixed) != w:
            skipped["拼接/条目不全"] += 1
            continue
        if not any(x["type"] == "root" for x in fixed):
            # 全部件都是词缀：保留末位为 root
            last = fixed[-1]
            rid = entries.get(norm(last["surface"]), {}).get("root")
            if rid is None:
                skipped["无 root 可挂"] += 1
                continue
            last["type"], last["id"] = "root", rid
        root_id = max((x for x in fixed if x["type"] == "root"), key=lambda x: len(x["surface"]))["id"]
        plan.append({"word": w, "parts": fixed, "root_id": root_id,
                     "pos": r["pos"] or "", "gloss": r["gloss_zh"] or "", "src": r["source_url"] or ""})

    out = {"generated_at": now(), "dry_run": not args.apply, "targets": len(WORDS),
           "planned": len(plan), "skipped": dict(skipped),
           "detail": [{"word": p["word"],
                       "parts": [(x["surface"], x["type"]) for x in p["parts"]]} for p in plan]}

    if args.apply and plan:
        os.makedirs(BACKUP_DIR, exist_ok=True)
        bak = os.path.join(BACKUP_DIR, "etymology.db.bak-" + datetime.now().strftime("%Y%m%d-%H%M%S") + "-pre-restore11")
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
            mj = [{"surface": x["surface"], "id": x["id"], "type": x["type"], "from": "restore_eleven"}
                  for x in p["parts"]]
            con.execute(
                "update research set status='published', morphemes_json=?, root_id=?, updated_at=? where word=?",
                (json.dumps(mj, ensure_ascii=False), p["root_id"], ts, p["word"]))
            con.execute(
                "insert into admin_log(action,target,detail,created_at) values(?,?,?,?)",
                ("words.restore_eleven", "words#%s" % wid,
                 "%s | %s | 旧复合判据误杀，按构词式连字符恢复"
                 % (p["word"], " + ".join("%s(%s)" % (x["surface"], x["type"]) for x in p["parts"])), ts))
        con.execute(
            "insert into admin_log(action,target,detail,created_at) values(?,?,?,?)",
            ("words.restore_eleven", "batch", "恢复 %d 条" % len(plan), ts))
        con.commit()
        out["restored"] = len(plan)
        out["words_after"] = con.execute("select count(*) from words").fetchone()[0]

    con.close()
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8", newline="\n") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    print(json.dumps({k: out[k] for k in ("dry_run", "targets", "planned", "skipped", "detail",
                                          "restored", "words_after") if k in out},
                     ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
