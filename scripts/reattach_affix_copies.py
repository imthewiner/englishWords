"""DXK-74 第 1 步：把「原文写成 X- / -X、却挂 root 副本」的部件重挂到已有词缀副本。

口径（2026-12-01 巡检）：
  - 只用该词匹配的 etymology_en 构词式里的连字符（`photo- + -graph`），不用整段散文，
    避免词源树碎片里的假连字符；
  - 当前 kind=root、且 entries 已有同形 prefix/suffix 副本 → 重挂；
  - 重挂后必须仍有 ≥1 root：若全部件都会变词缀，保留最长（同长取末位）的候选当 root；
  - 构词式标了词缀但库里没有对应副本的，只出清单，不挂。

输出：
  data/reports/affix_reattach.json
  _work/affix_reattach_review.json（无副本待核清单）

用法：
  python scripts/reattach_affix_copies.py --dry-run
  python scripts/reattach_affix_copies.py --apply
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
import blocked_after_f as B  # noqa: E402

DB = os.path.join(ROOT, "data", "db", "etymology.db")
BACKUP_DIR = os.path.join(ROOT, "_work", "backups")
OUT = os.path.join(ROOT, "data", "reports", "affix_reattach.json")
REVIEW = os.path.join(ROOT, "_work", "affix_reattach_review.json")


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
    ent: dict[str, dict[str, str]] = collections.defaultdict(dict)
    for r in con.execute("select id,type,form from entries"):
        f = norm(r["form"])
        if f:
            ent[f].setdefault(r["type"], r["id"])
    etym = {str(r[0]).lower(): (r[1] or "") for r in con.execute(
        "select word,etymology_en from research")}
    tpl_affix = B.load_jsonl_parts(B.TPL_AFFIX)
    words = list(con.execute("select id,word,root_id from words"))
    parts = collections.defaultdict(list)
    for r in con.execute("select word_id,seq,surface,kind,morpheme_id from word_parts order by word_id,seq"):
        parts[r["word_id"]].append({"seq": r["seq"], "surface": r["surface"],
                                    "kind": r["kind"], "id": r["morpheme_id"]})

    plan, review, skipped = [], [], []
    for r in words:
        wid, w = r["id"], str(r["word"]).lower()
        ps = parts.get(wid) or []
        roles = {k: v for k, v in expr_roles(etym.get(w, ""), w).items()
                 if v in ("prefix", "suffix")}
        # kaikki 词缀模板补证据：首件→prefix、末件→suffix（仅在该角色副本存在时才算）
        tpl = tpl_affix.get(w)
        if tpl:
            for i, part in enumerate(tpl):
                role = "prefix" if i == 0 else "suffix" if i == len(tpl) - 1 else None
                if role and part not in roles and role in ent.get(part, {}):
                    roles[part] = role
        cands = []
        rv = []
        for p in ps:
            if p["kind"] != "root":
                continue
            f = norm(p["surface"])
            role = roles.get(f)
            if role not in ("prefix", "suffix"):
                continue
            eid = ent.get(f, {}).get(role)
            if eid:
                cands.append({**p, "role": role, "new_id": eid})
            else:
                rv.append({"surface": p["surface"], "role": role})
        if rv:
            review.append({"word": w, "parts": rv})
        if not cands:
            continue
        # 先确定保留哪个 root：若当前 root_id 在候选里，保留末位候选（中心语），其余重挂；
        # 若 root_id 不在候选里，保留既有 root，候选全部重挂。
        cand_ids = {c["id"] for c in cands}
        if r["root_id"] in cand_ids:
            keep = max(cands, key=lambda x: x["seq"])
            moved = [c for c in cands if c["seq"] != keep["seq"]]
        else:
            # root_id 不在候选里：仅当候选不是唯一末位部件时才动，避免把中心语降成后缀、让前段冒充 root
            if len(cands) == 1 and cands[0]["seq"] == max(p["seq"] for p in ps):
                continue
            moved = list(cands)
        # 兜底：移动后必须仍有 root；若无，把末位移动项留在 root
        moved_seqs = {m["seq"] for m in moved}
        after = []
        for p in ps:
            if p["seq"] in moved_seqs:
                after.append(next(m["role"] for m in moved if m["seq"] == p["seq"]))
            else:
                after.append(p["kind"])
        if moved and "root" not in after:
            moved = [m for m in moved if m["seq"] != max(x["seq"] for x in moved)]
        if not moved:
            skipped.append({"word": w, "reason": "moving would drop root / demote head",
                            "cands": [(c["surface"], c["role"]) for c in cands]})
            continue
        plan.append({"word": w, "word_id": wid,
                     "moves": [{"seq": c["seq"], "surface": c["surface"], "from": c["id"],
                                "to": c["new_id"], "role": c["role"]} for c in moved]})

    out = {
        "generated_at": now(),
        "dry_run": not args.apply,
        "words": len(words),
        "reattach_words": len(plan),
        "reattach_parts": sum(len(p["moves"]) for p in plan),
        "by_role": dict(collections.Counter(m["role"] for p in plan for m in p["moves"])),
        "candidate_words": len(plan) + len(skipped),
        "skipped_words": len(skipped),
        "skipped_sample": skipped[:15],
        "review_words": len(review),
        "review_parts": sum(len(x["parts"]) for x in review),
        "plan_sample": plan[:15],
    }

    if args.apply and plan:
        os.makedirs(BACKUP_DIR, exist_ok=True)
        bak = os.path.join(BACKUP_DIR, "etymology.db.bak-" + datetime.now().strftime("%Y%m%d-%H%M%S") + "-pre-reattach")
        shutil.copy2(args.db, bak)
        out["backup"] = os.path.relpath(bak, ROOT).replace("\\", "/")
        ts = now()
        for rec in plan:
            wid = rec["word_id"]
            for m in rec["moves"]:
                con.execute("update word_parts set morpheme_id=?, kind=? where word_id=? and seq=?",
                            (m["to"], m["role"], wid, m["seq"]))
            ps = [{"seq": x[0], "surface": x[1], "kind": x[2], "id": x[3]} for x in con.execute(
                "select seq,surface,kind,morpheme_id from word_parts where word_id=? order by seq", (wid,))]
            rk = [p for p in ps if p["kind"] == "root"]
            if rk:
                con.execute("update words set root_id=? where id=?",
                            (max(rk, key=lambda x: x["seq"])["id"], wid))
            con.execute("update research set morphemes_json=?, updated_at=? where word=?",
                        (json.dumps([{"surface": p["surface"], "id": p["id"], "type": p["kind"],
                                      "from": "affix_copy"} for p in ps], ensure_ascii=False), ts, rec["word"]))
            con.execute(
                "insert into admin_log(action,target,detail,created_at) values(?,?,?,?)",
                ("words.reattach_affix_copy", "words#%s" % wid,
                 "%s | %s" % (rec["word"],
                              " ; ".join("%s→%s(%s)" % (m["surface"], m["role"], m["to"])
                                         for m in rec["moves"])), ts))
        con.execute(
            "insert into admin_log(action,target,detail,created_at) values(?,?,?,?)",
            ("words.reattach_affix_copy", "batch",
             "重挂 %d 词 / %d 部件；待核（无副本）%d 词"
             % (len(plan), out["reattach_parts"], len(review)), ts))
        con.commit()
        out["applied_words"] = len(plan)
        out["applied_parts"] = out["reattach_parts"]
        out["words_after"] = con.execute("select count(*) from words").fetchone()[0]

    con.close()
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8", newline="\n") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    with open(REVIEW, "w", encoding="utf-8", newline="\n") as f:
        json.dump({"count": len(review), "parts": sum(len(x["parts"]) for x in review),
                   "words": review}, f, ensure_ascii=False, indent=2)
    with open(os.path.join(ROOT, "_work", "affix_reattach_skipped.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump({"count": len(skipped), "words": skipped}, f, ensure_ascii=False, indent=2)
    print(json.dumps({k: out[k] for k in
                      ("dry_run", "words", "reattach_words", "reattach_parts", "by_role",
                       "review_words", "review_parts", "applied_words", "applied_parts", "words_after")
                      if k in out}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
