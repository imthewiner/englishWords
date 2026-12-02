"""DXK-75 追加：非连字符复合词入词族（维护者 2026-12-02 批准）。

`football = foot + ball`、`network = net + work` 这类两个自由词直接拼接，此前被模板路径的
复合守卫按政策挡下。本脚本只放行**有证据**的复合词：

  - 证据：`_work/tpl_affix.jsonl` 的词缀型模板，或 `etymology_en` 原文的 `A + B` 构词式；
  - 2–3 段，每段长度 ≥2，且每段都是 `master.txt` 里的自由词；
  - 每段必须有 root 条目，没有则按 provenance=compound_plain 建 root；
  - 表层拼接逐字符等于词形；
  - 不做 DP-only（无证据的一律不发）。

用法：
  python scripts/compound_plain_publish.py
  python scripts/compound_plain_publish.py --apply [--limit N]
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import blocked_after_f as B  # noqa: E402
import gap_unlock  # noqa: E402

DB = os.path.join(ROOT, "data", "db", "etymology.db")
REPORT = os.path.join(ROOT, "data", "reports", "compound_plain_publish.json")


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def norm(s: str) -> str:
    return "".join(ch for ch in str(s or "").lower() if "a" <= ch <= "z")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=DB)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--out", default=REPORT)
    args = ap.parse_args()

    ts = now()
    con = sqlite3.connect(args.db, timeout=120)
    con.row_factory = sqlite3.Row
    ent = B.Entries(con)
    published = {str(r[0]).lower() for r in con.execute("select word from words")}
    etym = {str(r[0]).lower(): (r[1] or "") for r in con.execute("select word, etymology_en from research")}
    master = B.load_master()
    tpl_affix = B.load_jsonl_parts(B.TPL_AFFIX)

    by_form = {}
    for r in con.execute("select id,type,form from entries"):
        by_form.setdefault(norm(r[2]), []).append((r[0], r[1]))

    def root_of(part: str):
        for eid, typ in by_form.get(norm(part), []):
            if typ == "root":
                return eid
        return None

    cands = [w for w in master if w not in published and "-" not in w and " " not in w]
    recs = []
    skip = {"no_evidence": 0, "parts_not_free": 0, "too_many": 0}
    for w in cands:
        tpl = tpl_affix.get(w)
        comp = gap_unlock.compose_parts(etym.get(w, ""), w) if etym.get(w) else None
        parts = tpl or comp
        if not parts:
            skip["no_evidence"] += 1
            continue
        parts = [p for p in parts if p]
        if not (2 <= len(parts) <= 3):
            skip["too_many"] += 1
            continue
        if any(len(p) < 2 or p not in master for p in parts):
            skip["parts_not_free"] += 1
            continue
        if "".join(parts) != w:
            skip["too_many"] += 1
            continue
        recs.append({"word": w, "parts": parts, "evidence": "template" if tpl else "compose"})

    if args.limit:
        recs = recs[: args.limit]
    to_create = sorted({p for r in recs for p in r["parts"] if not root_of(p)})
    print(json.dumps({"candidates": len(recs), "parts_to_create": len(to_create),
                      "skipped": skip, "sample": recs[:6]}, ensure_ascii=False))
    if not args.apply:
        return 0

    created = 0
    for part in to_create:
        eid = part + ".root"
        if con.execute("select 1 from entries where id=?", (eid,)).fetchone():
            eid = part + ".cp"
        con.execute(
            "insert into entries(id,type,form,display,meaning_zh,meaning_en,language,etymon,"
            "uncertain,extra_json,family_count,status,updated_at) "
            "values(?,?,?,?,'','','',null,0,?,0,'published',?)",
            (eid, "root", part, part,
             json.dumps({"source": "dxk75_compound_plain", "provenance": "compound_plain"},
                        ensure_ascii=False), ts),
        )
        by_form.setdefault(norm(part), []).append((eid, "root"))
        created += 1

    added = 0
    details = []
    for r in recs:
        w = r["word"]
        if con.execute("select 1 from words where word=?", (w,)).fetchone():
            continue
        pieces = []
        for p in r["parts"]:
            mid = root_of(p)
            if not mid:
                raise RuntimeError("%s: 部件未建档 %s" % (w, p))
            pieces.append({"surface": p, "id": mid, "type": "root"})
        if "".join(x["surface"] for x in pieces) != w:
            raise RuntimeError("%s 表层拼接错" % w)
        root_id = max(pieces, key=lambda x: len(x["surface"]))["id"]
        rr = con.execute("select id,source_url from research where word=?", (w,)).fetchone()
        src = (rr[1] if rr and rr[1] else "") or ("https://en.wiktionary.org/wiki/" + w)
        cur = con.execute(
            "insert into words(word,pos,gloss_zh,root_id,status,source_url,added_by,updated_at) "
            "values(?,'','',?,'published',?,'compound_plain_publish',?)",
            (w, root_id, src, ts),
        )
        wid = cur.lastrowid
        p0 = 0
        for seq, piece in enumerate(pieces):
            con.execute(
                "insert into word_parts(word_id,seq,morpheme_id,surface,start_pos,end_pos,kind) "
                "values(?,?,?,?,?,?,?)",
                (wid, seq, piece["id"], piece["surface"], p0, p0 + len(piece["surface"]), "root"),
            )
            p0 += len(piece["surface"])
        mj = [{"surface": x["surface"], "id": x["id"], "type": "root", "from": "compound_plain"}
              for x in pieces]
        note = "evidence:%s_compound | parts=%s" % (r["evidence"], " + ".join(r["parts"]))
        if rr:
            con.execute(
                "update research set morphemes_json=?, root_id=?, confidence='medium', status='published',"
                " note=?, anchor_ok=0, anchor_note=?, updated_at=? where id=?",
                (json.dumps(mj, ensure_ascii=False), root_id, note,
                 "复合词（两自由词拼接，维护者 2026-12-02 批准入词族）", ts, rr[0]),
            )
        con.execute(
            "insert into admin_log(action,target,detail,created_at) values(?,?,?,?)",
            ("words.publish_compound_plain", "words#%s" % wid,
             "%s | %s | evidence=%s" % (w, " + ".join(r["parts"]), r["evidence"]), ts),
        )
        added += 1
        details.append({"word": w, "parts": r["parts"], "evidence": r["evidence"]})
    con.commit()

    doc = {"generated_at": ts, "applied": True, "added": added,
           "entries_created": created, "skipped": skip, "details": details}
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(doc, f, ensure_ascii=False, indent=2)
    print(json.dumps({"added": added, "entries_created": created}, ensure_ascii=False))
    con.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
