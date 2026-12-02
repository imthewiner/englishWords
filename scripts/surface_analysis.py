#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""DXK-77 推定线（surface_analysis）：对 Wiktionary 没有词源段的词，按「有词源的基底 + 登记后缀 + 接缝规则」推定切分。

与 boundary_rules.py 的区别：证据不是原文的 `A + B`，而是
  ① 基底词有 Wiktionary 词源（research.etymology_en 非空）；
  ② 后缀是 kaikki 已登记的真后缀；
  ③ 接缝规则已登记且还原后逐字符等于词形；
  ④ 词类相容（-ed/-ing 的基底须是动词，-ness 的基底须是形容词……）。
落库全部标 `provenance=surface_analysis`，报告单列，抽样复核 >5% 停发。

用法：
  python scripts/surface_analysis.py --dry-run [--sample 100]
  python scripts/surface_analysis.py --apply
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
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import boundary_rules as B  # noqa: E402
import research  # noqa: E402

DB = os.path.join(ROOT, "data", "db", "etymology.db")
REPORTS = os.path.join(ROOT, "data", "reports")
BACKUP_DIR = os.path.join(ROOT, "_work", "backups")
REVIEW = os.path.join(ROOT, "_work", "surface_review.json")

# 后缀 → 允许的基底词类（kaikki pos 子串）。-er/-or 首批不纳入：corner/flower/tower
# 这类「自由词 + -er」假朋友太多，先不做代理名词。
SUFFIX_POS = {
    "ed": ("verb",), "ing": ("verb",),
    "s": ("noun", "verb"), "es": ("noun", "verb"),
    "ly": ("adj", "noun"),
    "ness": ("adj",), "ity": ("adj",), "est": ("adj",),
    "ment": ("verb",), "ation": ("verb",), "tion": ("verb",), "sion": ("verb",), "ion": ("verb",),
    "ive": ("verb", "noun"), "ous": ("noun",),
    "al": ("noun",), "ic": ("noun",), "ism": ("noun",), "ist": ("noun",),
    "ize": ("adj", "noun"), "ise": ("adj", "noun"),
    "able": ("verb",), "ible": ("verb",),
    "ful": ("noun",), "less": ("noun",),
    "hood": ("noun",), "ship": ("noun",), "ward": ("noun",), "wise": ("noun",),
    "y": ("noun", "verb"),
}


def base_variants(prefix: str) -> list[str]:
    out = [prefix]
    if prefix.endswith("i"):
        out.append(prefix[:-1] + "y")
    if len(prefix) >= 2 and prefix[-1] == prefix[-2]:
        out.append(prefix[:-1])
    out += [prefix + "e", prefix + "y"]
    seen, res = set(), []
    for x in out:
        if x and x not in seen:
            seen.add(x)
            res.append(x)
    return res


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=DB)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--sample", type=int, default=100)
    args = ap.parse_args()
    if not (args.apply or args.dry_run):
        args.dry_run = True

    con = sqlite3.connect(args.db, timeout=120)
    con.row_factory = sqlite3.Row
    entries = B.Entries(con)
    master = B.load_master()
    pre_wl, suf_wl = B.load_affix_whitelist()
    etym, pos_of = {}, {}
    for r in con.execute("select word, etymology_en, pos from research"):
        w = str(r["word"]).lower()
        if (r["etymology_en"] or "").strip():
            etym[w] = r["etymology_en"]
            pos_of[w] = (r["pos"] or "").lower()
    published = {str(r[0]).lower() for r in con.execute("select word from words")}

    suffixes = sorted({s for s in SUFFIX_POS if s in suf_wl}, key=len)
    targets = sorted(w for w in master if w not in etym)
    print(json.dumps({"targets": len(targets), "suffixes": len(suffixes)}), flush=True)

    records, rejected = [], collections.Counter()
    for w in targets:
        if len(w) < 4 or not w.isalpha():
            rejected["词形过短/非字母"] += 1
            continue
        best = None
        for s in suffixes:
            if not w.endswith(s) or len(w) <= len(s) + 2:
                continue
            prefix = w[: -len(s)]
            for base in base_variants(prefix):
                if base == w or len(base) < 3 or base not in master:
                    continue
                if base not in etym:
                    continue
                allowed = SUFFIX_POS[s]
                if not any(a in pos_of.get(base, "") for a in allowed):
                    continue
                seams = B.restore([base, s], w, entries, pre_wl, suf_wl, max_rules=1)
                if seams is None:
                    continue
                # 择优：基底越长越好（gamy = game+y，不是 gam+y），再取更短后缀
                key = (len(base), -len(s))
                if best is None or key > best[0]:
                    best = (key, base, s, seams)
        if best:
            _, base, s, seams = best
        else:
            base = s = seams = None
        if not best:
            rejected["无可推定切分"] += 1
            continue
        mid_b, typ_b = entries.pick(base, 0, 2)
        if mid_b and typ_b != "root":
            rejected["基底已被登记为词缀/字母"] += 1
            continue
        written = [x[1] for x in seams]
        if "".join(written) != w:
            rejected["表层拼接不等"] += 1
            continue
        records.append({
            "word": w, "base": base, "suffix": s,
            "parts": [base, s], "written": written,
            "rules": [x[0] for x in seams],
            "base_pos": pos_of.get(base, ""),
            "base_published": base in published,
            "base_etymology": (etym.get(base) or "")[:240],
        })

    # 跨字母段抽样
    buckets = collections.defaultdict(list)
    for r in records:
        buckets[r["word"][0]].append(r)
    sample, keys = [], sorted(buckets)
    while len(sample) < min(args.sample, len(records)) and keys:
        nxt = []
        for k in keys:
            if buckets[k]:
                sample.append(buckets[k].pop(0))
            if len(sample) >= min(args.sample, len(records)):
                break
            if buckets[k]:
                nxt.append(k)
        keys = nxt

    review = {}
    if os.path.exists(REVIEW):
        try:
            review = json.load(open(REVIEW, encoding="utf-8"))
        except json.JSONDecodeError:
            review = {}
    err_rate = review.get("error_rate")
    doc = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "method": "基底有 Wiktionary 词源 + 后缀为 kaikki 登记真后缀 + 词类相容 + 接缝规则还原后逐字符等于词形；-er/-or 首批不做。",
        "targets_no_etymology": len(targets),
        "candidates": len(records),
        "rejected": dict(rejected.most_common()),
        "suffix_dist": dict(collections.Counter(r["suffix"] for r in records).most_common()),
        "sample": sample,
        "sample_review": review,
        "gate": "抽样 100 条语义复核；错切率 >5% 整批不发。",
        "records": records,
    }
    os.makedirs(REPORTS, exist_ok=True)
    with open(os.path.join(REPORTS, "surface_analysis.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump(doc, f, ensure_ascii=False, indent=2)

    print(json.dumps({
        "targets": len(targets), "candidates": len(records),
        "rejected": dict(rejected.most_common(6)),
        "suffix_top": doc["suffix_dist"],
        "review": review.get("summary"),
        "sample_n": len(sample),
    }, ensure_ascii=False, indent=1))
    for r in sample[:40]:
        print("%-20s %-14s %-6s %-10s %s" % (r["word"], r["base"], r["suffix"],
                                             r["base_pos"], ",".join(r["rules"])))

    if args.apply:
        if err_rate is None:
            print(json.dumps({"apply": "refused", "reason": "缺抽样复核结果 _work/surface_review.json"}, ensure_ascii=False))
            con.close()
            return 2
        if float(err_rate) > 0.05:
            print(json.dumps({"apply": "refused", "reason": "抽样错切率 %s > 5%%" % err_rate}, ensure_ascii=False))
            con.close()
            return 2
        os.makedirs(BACKUP_DIR, exist_ok=True)
        bak = os.path.join(BACKUP_DIR, "etymology.db.bak-" + time.strftime("%Y%m%d-%H%M%S") + "-pre-surface")
        shutil.copy2(args.db, bak)
        ts = time.strftime("%Y-%m-%d %H:%M:%S")
        today = time.strftime("%Y-%m-%d")
        # 单一写者：先拿写锁，避免与并发的 research 补录互相覆盖
        con.execute("BEGIN IMMEDIATE")
        published_now = {str(x[0]).lower() for x in con.execute("select word from words")}
        created = 0
        for r in records:
            base = r["base"]
            if entries.types(base):
                continue
            eid = base + ".root"
            if entries.by_id.get(eid):
                eid = base + ".sa"
            con.execute(
                "insert into entries(id,type,form,display,meaning_zh,meaning_en,language,etymon,"
                "uncertain,extra_json,family_count,status,updated_at) "
                "values(?,?,?,?,'','','',null,0,?,0,'published',?)",
                (eid, "root", base, base,
                 json.dumps({"source": "dxk77_surface_analysis", "provenance": "surface_analysis"},
                            ensure_ascii=False), ts),
            )
            entries.by_form[base].append((eid, "root"))
            entries.by_id[eid] = {"type": "root", "form": base, "etymon": "",
                                  "extra": {"provenance": "surface_analysis"}}
            created += 1

        added = 0
        for r in records:
            w, base, s = r["word"], r["base"], r["suffix"]
            if w in published_now:
                continue
            pieces = []
            for i, p in enumerate(r["parts"]):
                mid, typ = entries.pick(p, i, 2)
                if not mid:
                    raise RuntimeError("%s: 部件未建档 %s" % (w, p))
                pieces.append({"form": p, "surface": r["written"][i], "id": mid, "type": typ})
            if "".join(x["surface"] for x in pieces) != w:
                raise RuntimeError("%s 表层拼接错" % w)
            roots = [x for x in pieces if x["type"] == "root"]
            if not roots:
                raise RuntimeError("%s 无 root" % w)
            root_id = max(roots, key=lambda x: len(x["form"]))["id"]
            src_r = con.execute("select source_url from research where word=?", (base,)).fetchone()
            src = (src_r[0] if src_r else "") or ("https://en.wiktionary.org/wiki/" + base)
            note = "evidence:surface_analysis | base=%s | suffix=-%s | rules=%s" % (
                base, s, ",".join(r["rules"]))
            ety = "Surface analysis (inferred): %s = %s + -%s. Base etymology: %s" % (
                w, base, s, (r["base_etymology"] or "").replace("\n", " ")[:200])
            cur = con.execute(
                "insert into words(word,pos,gloss_zh,root_id,status,source_url,added_by,updated_at) "
                "values(?,?,?,?,'published',?,'surface_analysis',?)",
                (w, "", "", root_id, src, ts),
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
                   "from": "surface_analysis"} for x in pieces]
            # research 行可能已被并发补录（DXK-75 全量补导）占位：有则 UPDATE，无则 INSERT
            existing = con.execute("select id from research where word=?", (w,)).fetchone()
            if existing:
                con.execute(
                    "update research set pos=?, etymology_en=?, source_site=?, source_page=?, source_url=?,"
                    " source_tier=?, source_label=?, morphemes_json=?, root_id=?, confidence='medium',"
                    " status='published', note=?, updated_at=?, anchor_ok=0, anchor_note=? where id=?",
                    ("", ety, "kaikki.org (Wiktionary 派生)", base, src,
                     "community", "社区编纂 · 非官方", json.dumps(mj, ensure_ascii=False),
                     root_id, note, today,
                     "surface_analysis：推定切分，基底词源见 " + base, existing[0]),
                )
            else:
                con.execute(
                    "insert into research(word,pos,gloss_zh,etymology_en,etymology_zh,summary_zh,"
                    "source_site,source_page,source_url,source_tier,source_label,morphemes_json,root_id,"
                    "confidence,status,note,created_at,updated_at,anchor_ok,anchor_note) "
                    "values(?,?,?,?, '','', ?,?,?,?,?, ?,?,?,?,?, ?,?, 0,?)",
                    (w, "", "", ety, "kaikki.org (Wiktionary 派生)", base, src,
                     "community", "社区编纂 · 非官方", json.dumps(mj, ensure_ascii=False),
                     root_id, "medium", "published", note, today, today,
                     "surface_analysis：推定切分，基底词源见 " + base),
                )
            con.execute(
                "insert into admin_log(action,target,detail,created_at) values(?,?,?,?)",
                ("words.publish_surface_analysis", "words#%s" % wid, note, ts),
            )
            added += 1
        mids = {x[1] for rec in records for x in [(0, entries.pick(rec["base"], 0, 2)[0])]}
        for mid in mids:
            if mid:
                con.execute("update entries set family_count=(select count(distinct word_id) from word_parts "
                            "where morpheme_id=entries.id) where id=?", (mid,))
        con.execute("insert into admin_log(action,target,detail,created_at) values(?,?,?,?)",
                    ("words.publish_surface_analysis", "batch",
                     "发布 %d 条推定切分；新建基底条目 %d" % (added, created), ts))
        con.commit()
        doc["words_added"] = added
        doc["entries_created"] = created
        doc["words_after"] = con.execute("select count(*) from words").fetchone()[0]
        doc["backup"] = os.path.relpath(bak, ROOT).replace("\\", "/")
        with open(os.path.join(REPORTS, "surface_analysis.json"), "w", encoding="utf-8", newline="\n") as f:
            json.dump(doc, f, ensure_ascii=False, indent=2)
        print(json.dumps({"words_after": doc["words_after"], "words_added": added,
                          "entries_created": created}, ensure_ascii=False))

    con.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
