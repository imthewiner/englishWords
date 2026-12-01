"""按 kaikki compound 模板名单回滚已发布复合词（DXK-74 巡检要求）。

口径：
  - 名单来自 _work/compound_words.json（etymology_templates name∈{compound,com}）；
  - 默认只回滚英语自由词复合（langs 含 en）。拉丁/希腊等词源层复合（adopt=ad+optō）
    不是「两个自由词拼接」，不撤，单独列入报告待定（--include-non-en 可强制全撤）；
  - 命中且已发布的词：删 words + word_parts，research 退回 draft，
    note 追加 compound_not_root_family，记 admin_log。

输出：
  data/reports/compound_rollback.json
  _work/compound_no_template.json（无模板但形如自由词拼接的清单，不自动撤）

用法：
  python scripts/rollback_compounds.py --dry-run
  python scripts/rollback_compounds.py --apply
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
COMP = os.path.join(ROOT, "_work", "compound_words.json")
MASTER = os.path.join(ROOT, "data", "wordlists", "master.txt")
BACKUP_DIR = os.path.join(ROOT, "_work", "backups")
OUT = os.path.join(ROOT, "data", "reports", "compound_rollback.json")
NO_TPL = os.path.join(ROOT, "_work", "compound_no_template.json")


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--include-non-en", action="store_true")
    ap.add_argument("--db", default=DB)
    args = ap.parse_args()
    if not (args.apply or args.dry_run):
        args.dry_run = True

    comp = json.load(open(COMP, encoding="utf-8"))["words"]
    master = {l.strip().lower() for l in open(MASTER, encoding="utf-8", errors="replace") if l.strip()}
    con = sqlite3.connect(args.db, timeout=60)
    con.row_factory = sqlite3.Row

    pub = {str(r[0]).lower(): r[1] for r in con.execute("select word,id from words")}
    parts = collections.defaultdict(list)
    for r in con.execute("select word_id,surface,kind from word_parts order by word_id,seq"):
        parts[r[0]].append((r[1], r[2]))

    hits, skipped = [], []
    for w, info in comp.items():
        if w not in pub:
            continue
        en = "en" in (info.get("langs") or [])
        if not en and not args.include_non_en:
            skipped.append({"word": w, "langs": info.get("langs"), "parts": info.get("parts")})
            continue
        wid = pub[w]
        hits.append({"word": w, "word_id": wid, "parts": parts.get(wid, []),
                     "tpl_parts": info.get("parts"), "langs": info.get("langs")})

    # 无模板但形如「全部件都是 master 整词、且无前缀/后缀」的清单（只报不撤）
    tpl_hit = {h["word"] for h in hits} | {s["word"] for s in skipped}
    no_tpl = []
    for w, wid in pub.items():
        ps = parts.get(wid, [])
        if len(ps) < 2 or w in tpl_hit:
            continue
        if all(s in master for s, _ in ps) and not any(k in ("prefix", "suffix") for _, k in ps):
            no_tpl.append({"word": w, "parts": " + ".join(s for s, _ in ps),
                           "kinds": "+".join(k for _, k in ps)})

    pat = collections.Counter()
    for h in hits:
        pat["+".join(k for _, k in h["parts"])] += 1

    # 当前切分形态：两自由词直拼（全 root 且全 master）vs 模板标 compound 但切分为词缀型
    allroot = [h["word"] for h in hits
               if len(h["parts"]) >= 2
               and all(k == "root" and s in master for s, k in h["parts"])]
    affixish = [h["word"] for h in hits if h["word"] not in set(allroot)]

    out = {
        "generated_at": now(),
        "dry_run": not args.apply,
        "compound_list": len(comp),
        "published_before": len(pub),
        "hits_en": len([h for h in hits]),
        "hits_skipped_non_en": len(skipped),
        "skipped_non_en": skipped,
        "by_part_kind": dict(pat.most_common()),
        "split_shape": {"two_free_words": len(allroot), "affix_shaped": len(affixish)},
        "affix_shaped_words": affixish,
        "rollback_words": [h["word"] for h in hits],
        "samples": [{"word": h["word"], "parts": [s for s, _ in h["parts"]],
                     "tpl_parts": h["tpl_parts"]} for h in hits[:20]],
        "no_template_heuristic": len(no_tpl),
        "no_template_samples": no_tpl[:30],
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(NO_TPL, "w", encoding="utf-8", newline="\n") as f:
        json.dump({"count": len(no_tpl), "words": no_tpl}, f, ensure_ascii=False, indent=2)

    if args.apply and hits:
        os.makedirs(BACKUP_DIR, exist_ok=True)
        bak = os.path.join(BACKUP_DIR, "etymology.db.bak-" + datetime.now().strftime("%Y%m%d-%H%M%S") + "-pre-compound-rollback")
        shutil.copy2(args.db, bak)
        out["backup"] = os.path.relpath(bak, ROOT).replace("\\", "/")
        ts = now()
        touched = set()
        for h in hits:
            wid = h["word_id"]
            mids = [r[0] for r in con.execute("select morpheme_id from word_parts where word_id=?", (wid,))]
            touched.update(mids)
            con.execute("delete from word_parts where word_id=?", (wid,))
            con.execute("delete from words where id=?", (wid,))
            con.execute(
                "update research set status='draft', "
                "note = coalesce(nullif(note,''),'') || ?, updated_at=? where word=?",
                (" | note=compound_not_root_family", ts, h["word"]),
            )
            con.execute(
                "insert into admin_log(action,target,detail,created_at) values(?,?,?,?)",
                ("words.rollback_compound", "words#%s" % wid,
                 "%s | parts=%s | kaikki_compound langs=%s | note=compound_not_root_family"
                 % (h["word"], " + ".join(s for s, _ in h["parts"]),
                    ",".join(h.get("langs") or [])), ts),
            )
        for mid in touched:
            con.execute(
                "update entries set family_count=(select count(distinct word_id) from word_parts "
                "where morpheme_id=entries.id) where id=?", (mid,))
        con.execute(
            "insert into admin_log(action,target,detail,created_at) values(?,?,?,?)",
            ("words.rollback_compound", "batch",
             "回滚英语复合词 %d 条；未撤非英语 %d 条；words %d→%d"
             % (len(hits), len(skipped), len(pub), len(pub) - len(hits)), ts),
        )
        con.commit()
        out["rolled_back"] = len(hits)
        out["published_after"] = con.execute("select count(*) from words").fetchone()[0]
        out["compound_share_after"] = 0.0
        out["no_template_share_after"] = round(len(no_tpl) * 100.0 / max(1, out["published_after"]), 2)

    con.close()
    with open(OUT, "w", encoding="utf-8", newline="\n") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    print(json.dumps({k: out[k] for k in
                      ("dry_run", "compound_list", "published_before", "hits_en",
                       "hits_skipped_non_en", "no_template_heuristic", "by_part_kind",
                       "rolled_back", "published_after", "no_template_share_after") if k in out},
                     ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
