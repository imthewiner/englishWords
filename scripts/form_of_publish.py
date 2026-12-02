"""DXK-75 追加：按 Wiktionary 的 form_of 证据发布屈折/派生形（维护者 2026-12-02 定）。

`abbreviated` = `abbreviate` + `ed`（e 脱落）这类，Wiktionary 的 senses.form_of 直接给出 lemma，
是原文证据，不是猜。本脚本只吃这一步：

  1. 候选来自 `_work/_inflect_candidates.json`（已做 POS 对齐、接缝规则匹配）；
  2. lemma 未建档且在 master.txt 里的，建 root 条目（provenance=form_of_base）；
  3. 后缀必须已在 entries（type=suffix）；
  4. 表层拼接逐字符等于词形；
  5. research.note 记 evidence:form_of | lemma | suffix，可回滚。

用法：
  python scripts/form_of_publish.py
  python scripts/form_of_publish.py --apply [--limit N]
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(ROOT, "data", "db", "etymology.db")
MASTER = os.path.join(ROOT, "data", "wordlists", "master.txt")
CAND = os.path.join(ROOT, "data", "reports", "inflect_candidates.json")
REPORT = os.path.join(ROOT, "data", "reports", "form_of_publish.json")


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def norm(s: str) -> str:
    return "".join(ch for ch in str(s or "").lower() if "a" <= ch <= "z")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=DB)
    ap.add_argument("--cand", default=CAND)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--out", default=REPORT)
    args = ap.parse_args()

    ts = now()
    master = {l.strip().lower() for l in open(MASTER, encoding="utf-8") if l.strip()}
    doc = json.load(open(args.cand, encoding="utf-8"))
    recs = doc["inflect"]
    if args.limit:
        recs = recs[: args.limit]

    con = sqlite3.connect(args.db, timeout=120)
    con.row_factory = sqlite3.Row
    published = {str(r[0]).lower() for r in con.execute("select word from words")}
    ent = {}
    for r in con.execute("select id,type,form from entries"):
        ent.setdefault(norm(r[2]), []).append((r[0], r[1]))

    def root_of(form: str) -> str | None:
        for eid, typ in ent.get(norm(form), []):
            if typ == "root":
                return eid
        return None

    todo = []
    skipped = {"published": 0, "suffix_missing": 0, "lemma_not_master": 0, "concat": 0}
    need_lemma = set()
    for r in reversed(recs):
        w, lemma, suf, rule = r["word"], r["lemma"], r["suffix"], r["rule"]
        if w in published:
            skipped["published"] += 1
            continue
        if not any(typ == "suffix" for _eid, typ in ent.get(norm(suf), [])):
            skipped["suffix_missing"] += 1
            continue
        if not root_of(lemma):
            if lemma not in master:
                skipped["lemma_not_master"] += 1
                continue
            need_lemma.add(lemma)
        # 按规则算表层
        if rule == "e_drop":
            lsurf = w[: -len(suf)]
        elif rule == "y_to_i":
            lsurf = w[: -len(suf) - 1] + "y"
        elif rule == "y_drop":
            lsurf = w[: -len(suf)] + "y"
        elif rule == "vowel_drop":
            lsurf = w[: -len(suf)]
        elif rule == "le_drop":
            lsurf = w[: -len(suf)] + "le"
        elif rule == "doubling":
            lsurf = w[: -len(suf) + 1]
        else:
            lsurf = w[: -len(suf)]
        if lsurf + suf != w:
            skipped["concat"] += 1
            continue
        todo.append({"word": w, "lemma": lemma, "suffix": suf, "rule": rule,
                     "lemma_surface": lsurf})

    print(json.dumps({"candidates": len(recs), "todo": len(todo),
                      "lemma_to_create": len(need_lemma), "skipped": skipped}, ensure_ascii=False))
    if not args.apply:
        return 0

    created_lemma = 0
    for lemma in sorted(need_lemma):
        eid = lemma + ".root"
        if con.execute("select 1 from entries where id=?", (eid,)).fetchone():
            eid = lemma + ".fo"
        con.execute(
            "insert into entries(id,type,form,display,meaning_zh,meaning_en,language,etymon,"
            "uncertain,extra_json,family_count,status,updated_at) "
            "values(?,?,?,?,'','','',null,0,?,0,'published',?)",
            (eid, "root", lemma, lemma,
             json.dumps({"source": "dxk75_form_of", "provenance": "form_of_base"},
                        ensure_ascii=False), ts),
        )
        ent.setdefault(norm(lemma), []).append((eid, "root"))
        created_lemma += 1

    added = 0
    details = []
    for r in todo:
        w, lemma, suf = r["word"], r["lemma"], r["suffix"]
        if con.execute("select 1 from words where word=?", (w,)).fetchone():
            continue
        lid = root_of(lemma)
        sid = next(eid for eid, typ in ent[norm(suf)] if typ == "suffix")
        pieces = [{"surface": r["lemma_surface"], "id": lid, "type": "root"},
                  {"surface": suf, "id": sid, "type": "suffix"}]
        if "".join(x["surface"] for x in pieces) != w:
            raise RuntimeError("%s 表层拼接错" % w)
        src_r = con.execute("select source_url from research where word=?", (w,)).fetchone()
        src = (src_r[0] if src_r and src_r[0] else "") or ("https://en.wiktionary.org/wiki/" + w)
        cur = con.execute(
            "insert into words(word,pos,gloss_zh,root_id,status,source_url,added_by,updated_at) "
            "values(?,'','',?,'published',?,'form_of_publish',?)",
            (w, lid, src, ts),
        )
        wid = cur.lastrowid
        p0 = 0
        for seq, piece in enumerate(pieces):
            con.execute(
                "insert into word_parts(word_id,seq,morpheme_id,surface,start_pos,end_pos,kind) "
                "values(?,?,?,?,?,?,?)",
                (wid, seq, piece["id"], piece["surface"], p0, p0 + len(piece["surface"]), piece["type"]),
            )
            p0 += len(piece["surface"])
        mj = [{"surface": x["surface"], "id": x["id"], "type": x["type"],
               "from": "form_of", "seam_rule": r["rule"]} for x in pieces]
        note = "evidence:form_of | lemma=%s | suffix=-%s | rule=%s" % (lemma, suf, r["rule"])
        rr = con.execute("select id from research where word=?", (w,)).fetchone()
        if rr:
            con.execute(
                "update research set morphemes_json=?, root_id=?, confidence='high', status='published',"
                " note=?, anchor_ok=1, anchor_note=?, updated_at=? where id=?",
                (json.dumps(mj, ensure_ascii=False), lid, note,
                 "Wiktionary form_of 指向 lemma", ts, rr[0]),
            )
        con.execute(
            "insert into admin_log(action,target,detail,created_at) values(?,?,?,?)",
            ("words.publish_form_of", "words#%s" % wid,
             "%s | %s + -%s | rule=%s | evidence=form_of" % (w, lemma, suf, r["rule"]), ts),
        )
        added += 1
        details.append({"word": w, "lemma": lemma, "suffix": suf, "rule": r["rule"]})
    con.commit()

    out = {"generated_at": ts, "applied": True, "added": added,
           "lemma_entries_created": created_lemma, "skipped": skipped, "details": details}
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    print(json.dumps({"added": added, "lemma_entries_created": created_lemma}, ensure_ascii=False))
    con.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
