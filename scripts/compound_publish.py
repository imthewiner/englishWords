"""DXK-75 追加：连字符复合词入词族（维护者 2026-12-02 定：复合词是标准形式，不该放弃）。

口径：
  - 词形按 `-` 切分，2–3 段，每段长度 ≥2；
  - 每段必须是 master.txt 里的自由词（不在 master 的不发）；
  - 每段在 entries 里有 root 条目，没有则按 provenance=hyphen_compound 建 root；
  - 表层拼接必须逐字符等于词形；
  - 证据类型记 evidence:hyphen_compound，research.note 写明分段，可回滚。

用法：
  python scripts/compound_publish.py --dry-run
  python scripts/compound_publish.py --apply [--limit N]
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import sqlite3
import sys
import time
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
DB = os.path.join(ROOT, "data", "db", "etymology.db")
MASTER = os.path.join(ROOT, "data", "wordlists", "master.txt")
REPORT = os.path.join(ROOT, "data", "reports", "compound_publish.json")


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def norm(s: str) -> str:
    return "".join(ch for ch in str(s or "").lower() if "a" <= ch <= "z")


def load_master() -> set[str]:
    with open(MASTER, encoding="utf-8") as f:
        return {line.strip().lower() for line in f if line.strip()}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=DB)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--out", default=REPORT)
    args = ap.parse_args()

    ts = now()
    master = load_master()
    con = sqlite3.connect(args.db, timeout=120)
    con.row_factory = sqlite3.Row
    published = {str(r[0]).lower() for r in con.execute("select word from words")}
    recs = []
    for r in con.execute("select word from research"):
        w = str(r[0]).lower()
        if w in published or "-" not in w:
            continue
        parts = [p for p in w.split("-") if p]
        if not (2 <= len(parts) <= 3):
            continue
        if any(len(p) < 2 or p not in master for p in parts):
            continue
        recs.append({"word": w, "parts": parts})

    if args.limit:
        recs = recs[: args.limit]

    # 每个部件选 root 条目，缺则建
    by_form: dict[str, list[tuple[str, str]]] = collections.defaultdict(list)
    for r in con.execute("select id,type,form from entries"):
        by_form[norm(r[2])].append((r[0], r[1]))

    def pick_root(part: str) -> str | None:
        for eid, typ in by_form.get(norm(part), []):
            if typ == "root":
                return eid
        return None

    to_create = sorted({p for r in recs for p in r["parts"] if not pick_root(p)})
    print(json.dumps({"candidates": len(recs), "parts_to_create": len(to_create)}, ensure_ascii=False))

    if not args.apply:
        doc = {"generated_at": ts, "dry_run": True, "candidates": len(recs),
               "parts_to_create": to_create[:50],
               "sample": recs[:20]}
        os.makedirs(os.path.dirname(args.out), exist_ok=True)
        with open(args.out, "w", encoding="utf-8", newline="\n") as f:
            json.dump(doc, f, ensure_ascii=False, indent=2)
        print(json.dumps(doc["sample"][:5], ensure_ascii=False))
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
             json.dumps({"source": "dxk75_compound", "provenance": "hyphen_compound"},
                        ensure_ascii=False), ts),
        )
        by_form[norm(part)].append((eid, "root"))
        created += 1

    added = 0
    skipped = 0
    details = []
    for r in recs:
        w = r["word"]
        if con.execute("select 1 from words where word=?", (w,)).fetchone():
            skipped += 1
            continue
        pieces = []
        for i, p in enumerate(r["parts"]):
            mid = pick_root(p)
            if not mid:
                raise RuntimeError("%s: 部件未建档 %s" % (w, p))
            pieces.append({"surface": p, "id": mid, "type": "root"})
        surface = "-".join(x["surface"] for x in pieces)
        if surface != w:
            raise RuntimeError("%s: 表层拼接 %s" % (w, surface))
        root_id = max(pieces, key=lambda x: len(x["surface"]))["id"]
        rr = con.execute("select id,source_url from research where word=?", (w,)).fetchone()
        src = (rr[1] if rr and rr[1] else "") or ("https://en.wiktionary.org/wiki/" + w.replace(" ", "_"))
        cur = con.execute(
            "insert into words(word,pos,gloss_zh,root_id,status,source_url,added_by,updated_at) "
            "values(?,'','',?,'published',?,'compound_publish',?)",
            (w, root_id, src, ts),
        )
        wid = cur.lastrowid
        p0 = 0
        for seq, piece in enumerate(pieces):
            # 连字符不是词素：附着到前一段的 surface 上，保证 surface 拼接逐字符等于词形
            surf = piece["surface"] + ("" if seq == len(pieces) - 1 else "-")
            con.execute(
                "insert into word_parts(word_id,seq,morpheme_id,surface,start_pos,end_pos,kind) "
                "values(?,?,?,?,?,?,?)",
                (wid, seq, piece["id"], surf, p0, p0 + len(surf), piece["type"]),
            )
            p0 += len(surf)
        mj = [{"surface": x["surface"] + ("" if i == len(pieces) - 1 else "-"),
               "id": x["id"], "type": x["type"], "from": "hyphen_compound"}
              for i, x in enumerate(pieces)]
        note = "evidence:hyphen_compound | parts=%s" % " + ".join(r["parts"])
        if rr:
            con.execute(
                "update research set morphemes_json=?, root_id=?, confidence='medium', "
                "status='published', note=?, anchor_ok=0, anchor_note=?, updated_at=? where id=?",
                (json.dumps(mj, ensure_ascii=False), root_id, note,
                 "连字符复合：按 - 分段，各段为 master 自由词", ts, rr[0]),
            )
        con.execute(
            "insert into admin_log(action,target,detail,created_at) values(?,?,?,?)",
            ("words.publish_hyphen_compound", "words#%s" % wid,
             "%s | %s | evidence=hyphen_compound" % (w, " + ".join(r["parts"])), ts),
        )
        added += 1
        details.append({"word": w, "parts": r["parts"], "root_id": root_id})
    con.commit()

    doc = {"generated_at": ts, "applied": True, "added": added, "skipped": skipped,
           "entries_created": created, "details": details}
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(doc, f, ensure_ascii=False, indent=2)
    print(json.dumps({k: doc[k] for k in ("added", "skipped", "entries_created")}, ensure_ascii=False))
    con.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
