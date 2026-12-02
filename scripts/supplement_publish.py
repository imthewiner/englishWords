"""DXK-75 追加：两条补充线（维护者 2026-12-02 同意）。

1. template 线：kaikki `etymology_templates` 的 af/prefix/suffix/compound 数字参数就是原文构词式，
   按它发布（evidence=etymology_template）。
2. inferred 线：DP 零残留且结构全过、或只差一个连接元音的词，标 inferred 发布
   （evidence=surface_inferred，confidence=low），并与原文证据分开记。

用法：
  python scripts/supplement_publish.py                 # 只统计
  python scripts/supplement_publish.py --apply [--limit N]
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
import blocked_after_f as B  # noqa: E402
import dp_estimate  # noqa: E402
import gap_unlock  # noqa: E402
import research  # noqa: E402

DB = os.path.join(ROOT, "data", "db", "etymology.db")
TPLP = os.path.join(ROOT, "_work", "_tpl_parts.json")
REPORT = os.path.join(ROOT, "data", "reports", "supplement_publish.json")
VOWEL = set("aeiou")


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def norm(s: str) -> str:
    return "".join(ch for ch in str(s or "").lower() if "a" <= ch <= "z")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=DB)
    ap.add_argument("--tpl", default=TPLP)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--no-inferred", action="store_true")
    ap.add_argument("--with-inferred", action="store_true",
                    help="推定线默认关闭：抽样审计显示零残留 DP 切分错误率约五成，未经批准不要开")
    ap.add_argument("--out", default=REPORT)
    args = ap.parse_args()

    ts = now()
    con = sqlite3.connect(args.db, timeout=120)
    con.row_factory = sqlite3.Row
    ent = B.Entries(con)
    words = {str(r[0]).lower() for r in con.execute("select word from words")}
    etym = {str(r[0]).lower(): (r[1] or "") for r in con.execute("select word, etymology_en from research")}
    catalog = research.load_catalog(con)
    master = B.load_master()
    tpl_affix = B.load_jsonl_parts(B.TPL_AFFIX)
    by_form = {}
    for r in con.execute("select id,type,form from entries"):
        by_form.setdefault(norm(r[2]), []).append((r[0], r[1]))
    tpl_parts = json.load(open(args.tpl, encoding="utf-8")) if os.path.exists(args.tpl) else {}

    def pick(form: str, prefer: str | None = None):
        rows = by_form.get(norm(form), [])
        if prefer:
            for eid, typ in rows:
                if typ == prefer:
                    return eid, typ
        for eid, typ in rows:
            if typ in ("root", "suffix", "prefix", "letter"):
                return eid, typ
        return None, None

    def ensure(form: str, kind: str) -> str:
        eid, typ = pick(form, kind)
        if eid:
            return eid
        base = norm(form)
        eid = base + "." + {"root": "root", "suffix": "suffix", "prefix": "prefix"}.get(kind, "m")
        if con.execute("select 1 from entries where id=?", (eid,)).fetchone():
            eid = base + ".dx"
        con.execute(
            "insert into entries(id,type,form,display,meaning_zh,meaning_en,language,etymon,"
            "uncertain,extra_json,family_count,status,updated_at) "
            "values(?,?,?,?,'','','',null,0,?,0,'published',?)",
            (eid, kind, base, base,
             json.dumps({"source": "dxk75_supplement", "provenance": "supplement_part"},
                        ensure_ascii=False), ts),
        )
        by_form.setdefault(base, []).append((eid, kind))
        return eid

    tpl_recs = []
    skip_t = collections.Counter()
    for w, info in tpl_parts.items():
        if w in words:
            continue
        parts = [norm(p) for p in info["parts"]]
        if not (2 <= len(parts) <= 4) or any(not p for p in parts):
            skip_t["bad_parts"] += 1
            continue
        if any(len(p) == 1 and p not in VOWEL for p in parts):
            skip_t["single_consonant"] += 1
            continue
        if len(set(parts)) == 1:
            skip_t["repeat"] += 1
            continue
        tpl_recs.append({"word": w, "parts": parts, "rules": info.get("rules") or []})

    inf_recs = []
    skip_i = collections.Counter()
    if args.with_inferred and not args.no_inferred:
        trie = dp_estimate.build_trie(catalog)
        for w in sorted(master - words):
            if w in {r["word"] for r in tpl_recs}:
                continue
            txt = etym.get(w, "")
            if not txt.strip() or w in tpl_affix or gap_unlock.compose_parts(txt, w):
                continue
            pieces, _ = dp_estimate.segment_fast(w, trie)
            if not pieces:
                skip_i["no_split"] += 1
                continue
            resid = [p for p in pieces if not p.get("id")]
            total = sum(len(p["surface"]) for p in resid)
            if total == 0:
                if not research.pick_root(pieces):
                    skip_i["no_root"] += 1
                    continue
                parts, kinds = [p["surface"] for p in pieces], [p.get("type") or "root" for p in pieces]
                rules = ["identity"] * len(parts)
            elif total == 1 and resid[0]["surface"] in VOWEL:
                if not research.pick_root(pieces):
                    skip_i["no_root"] += 1
                    continue
                parts, kinds, rules = [], [], []
                for p in pieces:
                    if p.get("id"):
                        parts.append(p["surface"]); kinds.append(p.get("type") or "root"); rules.append("identity")
                    else:
                        parts.append(p["surface"]); kinds.append("letter"); rules.append("link_vowel")
            else:
                skip_i["residue"] += 1
                continue
            inf_recs.append({"word": w, "parts": parts, "kinds": kinds, "rules": rules})

    if args.limit:
        tpl_recs = tpl_recs[: args.limit]
        inf_recs = inf_recs[: args.limit]
    print(json.dumps({"template": len(tpl_recs), "inferred": len(inf_recs),
                      "skip_template": dict(skip_t), "skip_inferred": dict(skip_i),
                      "sample_tpl": tpl_recs[:5], "sample_inf": inf_recs[:5]}, ensure_ascii=False))
    if not args.apply:
        return 0

    added_t = added_i = 0
    for recs, kind, conf in ((tpl_recs, "etymology_template", "medium"),
                             (inf_recs, "surface_inferred", "low")):
        for r in recs:
            w = r["word"]
            if con.execute("select 1 from words where word=?", (w,)).fetchone():
                continue
            pieces = []
            for i, p in enumerate(r["parts"]):
                k = (r["kinds"][i] if r.get("kinds") else
                     ("suffix" if i == len(r["parts"]) - 1 and len(p) > 1 else
                      "prefix" if i == 0 and len(p) > 1 else "root"))
                if len(p) == 1 and p in VOWEL:
                    k = "letter"
                eid = ensure(p, k)
                real = next((typ for e, typ in by_form.get(norm(p), []) if e == eid), None)
                if real in ("root", "suffix", "prefix", "letter"):
                    k = real
                pieces.append({"surface": p, "id": eid, "type": k})

            # 表层还原：按规则把重叠字符还原成词形
            surfaces = []
            for i, piece in enumerate(pieces):
                rule = r["rules"][i] if i < len(r["rules"]) else "identity"
                surf = piece["surface"]
                if rule in ("e_drop", "y_drop", "vowel_drop", "le_drop"):
                    surfaces.append(surf)
                elif rule == "y_to_i":
                    surfaces.append(surf[:-1] + "i" if surf else surf)
                else:
                    surfaces.append(surf)
            if "".join(surfaces) != w:
                # 用词形直接切片兜底：按部件长度顺序分配
                surfaces = []
                pos = 0
                for piece in pieces:
                    surfaces.append(w[pos:pos + len(piece["surface"])])
                    pos += len(piece["surface"])
            if "".join(surfaces) != w:
                continue
            roots = [x for x in pieces if x["type"] == "root"]
            root_id = (max(roots, key=lambda x: len(x["surface"]))["id"] if roots else pieces[0]["id"])
            rr = con.execute("select id,source_url from research where word=?", (w,)).fetchone()
            src = (rr[1] if rr and rr[1] else "") or ("https://en.wiktionary.org/wiki/" + w)
            cur = con.execute(
                "insert into words(word,pos,gloss_zh,root_id,status,source_url,added_by,updated_at) "
                "values(?,'','',?,'published',?,?,?)",
                (w, root_id, src, "supplement_" + kind, ts),
            )
            wid = cur.lastrowid
            p0 = 0
            for seq, (piece, surf) in enumerate(zip(pieces, surfaces)):
                con.execute(
                    "insert into word_parts(word_id,seq,morpheme_id,surface,start_pos,end_pos,kind) "
                    "values(?,?,?,?,?,?,?)",
                    (wid, seq, piece["id"], surf, p0, p0 + len(surf), piece["type"]),
                )
                p0 += len(surf)
            mj = [{"surface": s, "id": x["id"], "type": x["type"], "from": kind}
                  for s, x in zip(surfaces, pieces)]
            note = "evidence:%s | parts=%s" % (kind, " + ".join(r["parts"]))
            if rr:
                con.execute(
                    "update research set morphemes_json=?, root_id=?, confidence=?, status='published',"
                    " note=?, anchor_ok=?, anchor_note=?, updated_at=? where id=?",
                    (json.dumps(mj, ensure_ascii=False), root_id, conf, note,
                     1 if kind == "etymology_template" else 0,
                     "kaikki etymology_templates" if kind == "etymology_template" else "推定切分（无原文构词式）",
                     ts, rr[0]),
                )
            con.execute(
                "insert into admin_log(action,target,detail,created_at) values(?,?,?,?)",
                ("words.publish_" + kind, "words#%s" % wid,
                 "%s | %s | evidence=%s" % (w, " + ".join(r["parts"]), kind), ts),
            )
            if kind == "etymology_template":
                added_t += 1
            else:
                added_i += 1
    con.commit()

    doc = {"generated_at": ts, "applied": True, "template_added": added_t, "inferred_added": added_i,
           "skip_template": dict(skip_t), "skip_inferred": dict(skip_i)}
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(doc, f, ensure_ascii=False, indent=2)
    print(json.dumps({"template_added": added_t, "inferred_added": added_i}, ensure_ascii=False))
    con.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
