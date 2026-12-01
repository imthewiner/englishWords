"""给「既是词缀又是词根」的词形建同形词根条目并互相关联（DXK-68 续）。

背景（维护者 2026-12-01）：
    英语里一个词形本身不排斥既是词缀又是词根（pyro- 是前缀，pyrogenic 里它当根；
    crypt- 是前缀，decrypt 里它是根）。原 research.load_catalog 里
    「与任何 prefix/suffix 同形的词素不得作为 root」是为一刀切挡 ment/nes 那类假根，
    但把真实的两栖词形一起挡了，导致 166 条模板词卡在「需 root 但有同名词缀」。

做法：
    1. 候选 = type ∈ {prefix, suffix} 的条目，其 form 归一词形长度 ≥3（与 DP 的 root ≥3 约束一致），
       且模板/DP 需要它当 root。
    2. 已有同形 root → 只补关联；没有 → 建 root 条目（id 用 <form>.root 避让），
       写 extra_json.polyvalent=true + related_affix，并把 related_root 写回词缀条目。
    3. research.load_catalog 只对「标了 polyvalent / related_affix 的 root」放行，
       未标记的同形 root 仍按原规则排除（ment 那类假根不受影响）。

用法
  python scripts/build_polyvalent_roots.py --dry-run
  python scripts/build_polyvalent_roots.py --apply
  python scripts/build_polyvalent_roots.py --apply --db _work/db_poly.db   # 试验副本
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
DB = os.path.join(ROOT, "data", "db", "etymology.db")
MASTER = os.path.join(ROOT, "data", "wordlists", "master.txt")
WHITELIST = os.path.join(ROOT, "_work", "affix_whitelist.json")
TPL = os.path.join(ROOT, "_work", "tpl_affix.jsonl")
BACKUP_DIR = os.path.join(ROOT, "_work", "backups")
OUT = os.path.join(ROOT, "_work", "polyvalent_roots.json")

sys.path.insert(0, os.path.join(ROOT, "scripts"))
import publish_templates as PT  # noqa: E402

MIN_ROOT_LEN = 3          # 与 research.segment 的「root 长度 ≥3」一致


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def bare_form(form: str) -> str:
    return PT.bare_form(form)


def variants_of(extra: str) -> list[str]:
    try:
        return [bare_form(v) for v in (json.loads(extra or "{}").get("variants") or []) if bare_form(v)]
    except Exception:
        return []


def load_json(path: str, key: str | None = None):
    with open(path, encoding="utf-8") as f:
        d = json.load(f)
    return d[key] if key else d


def plan(con: sqlite3.Connection) -> dict:
    wl = load_json(WHITELIST, "counts")
    evidence = set(wl["prefix"]) | set(wl["suffix"]) | set(wl["combining"])
    master = PT.load_master()

    ents = [dict(id=r[0], type=r[1], form=r[2], fc=r[3], extra=r[4])
            for r in con.execute(
                "select id, type, form, coalesce(family_count,0), coalesce(extra_json,'') from entries")]

    roots: dict[str, list[dict]] = collections.defaultdict(list)
    for e in ents:
        if e["type"] == "root":
            for f in [bare_form(e["form"])] + variants_of(e["extra"]):
                if f:
                    roots[f].append(e)

    # 模板里需要当 root 的词形（位置推断给的 dt 中 type=root 的那些）
    rows = [json.loads(l) for l in open(TPL, encoding="utf-8") if l.strip()]
    rows = [{"word": r["word"].lower(), "parts": [str(x).strip().lower() for x in r["parts"]]} for r in rows]
    existing = PT.load_entries(con)
    P = {f for f, ts in existing.items() if "prefix" in ts}
    S = {f for f, ts in existing.items() if "suffix" in ts}
    need_root: collections.Counter = collections.Counter()
    for r in rows:
        if "".join(r["parts"]) != r["word"]:
            continue
        for f, t in PT.desired_types(r["parts"], P, S):
            if t == "root":
                need_root[f] += 1

    affix_of: dict[str, list[dict]] = collections.defaultdict(list)
    for e in ents:
        if e["type"] in ("prefix", "suffix"):
            for f in [bare_form(e["form"])] + variants_of(e["extra"]):
                if f:
                    affix_of[f].append(e)

    create, link = [], []
    skipped = collections.Counter()
    for f, n in sorted(need_root.items(), key=lambda kv: -kv[1]):
        if f in roots:
            # 已有同形 root：只补关联（双向）
            for r in roots[f]:
                if not (r["extra"] and json.loads(r["extra"] or "{}").get("polyvalent")):
                    for a in affix_of.get(f, []):
                        link.append({"root": r["id"], "affix": a["id"], "form": f, "need": n})
            continue
        affixes = affix_of.get(f, [])
        if not affixes:
            skipped["无同形词缀条目"] += 1
            continue
        if len(f) < MIN_ROOT_LEN:
            skipped["词形短于 %d，不建根（与 DP 的 root≥3 一致）" % MIN_ROOT_LEN] += 1
            continue
        it = [a for a in affixes if a["type"] == "prefix"] or affixes
        a = sorted(it, key=lambda x: (-int(f in evidence), -x["fc"]))[0]
        create.append({
            "form": f,
            "need": n,
            "affix_id": a["id"],
            "affix_type": a["type"],
            "affix_fc": a["fc"],
            "whitelisted_affix": f in evidence,
            "standalone_word": f in master,
        })

    # 第二轮：所有「同形既有 root 又有词缀」且本身是独立词（master.txt）的词形，
    # 一律互相关联。否则新造出的 -flash 后缀条目会把 flash 这个真词根从 DP 目录里挤掉
    # （load_catalog 的默认排除规则），flashing 就会退化成 f|lash|ing。
    linked_roots = {l["root"] for l in link}
    for f, rs in roots.items():
        if not f or f not in affix_of or f not in master:
            continue
        for r in rs:
            if r["id"] in linked_roots:
                continue
            try:
                if json.loads(r["extra"] or "{}").get("polyvalent"):
                    continue
            except Exception:
                pass
            for a in affix_of[f]:
                link.append({"root": r["id"], "affix": a["id"], "form": f,
                             "need": need_root.get(f, 0), "via": "standalone"})
                linked_roots.add(r["id"])

    return {"create": create, "link": link, "skipped": dict(skipped),
            "need_root_forms": len(need_root), "whitelist_sizes": {k: len(v) for k, v in wl.items()}}


def backup_db(db: str) -> str:
    os.makedirs(BACKUP_DIR, exist_ok=True)
    dst = os.path.join(BACKUP_DIR, "etymology.db.poly-" + datetime.now().strftime("%Y%m%d-%H%M%S"))
    shutil.copy2(db, dst)
    return dst


def apply(con: sqlite3.Connection, p: dict) -> dict:
    ts = now()
    used = {i for (i,) in con.execute("select id from entries")}
    con.execute("BEGIN IMMEDIATE")
    created = linked = 0
    try:
        for c in p["create"]:
            f = c["form"]
            rid = f if f not in used else "%s.root" % f
            if rid in used:
                rid = "%s.root" % f
                if rid in used:
                    continue
            used.add(rid)
            extra = {
                "source": "polyvalent_affix",
                "polyvalent": True,
                "related_affix": {"id": c["affix_id"], "type": c["affix_type"]},
                "evidence": {
                    "affix": "kaikki" if c["whitelisted_affix"] else "template",
                    "standalone_word": c["standalone_word"],
                    "template_need": c["need"],
                },
            }
            con.execute(
                "insert into entries(id,type,form,display,meaning_zh,meaning_en,language,etymon,"
                "uncertain,extra_json,family_count,status,updated_at) "
                "values(?,?,?,?,'','','',null,0,?,0,'published',?)",
                (rid, "root", f, f, json.dumps(extra, ensure_ascii=False), ts),
            )
            # 反向关联写回词缀条目
            row = con.execute("select coalesce(extra_json,'') from entries where id=?", (c["affix_id"],)).fetchone()
            try:
                ax = json.loads(row[0] or "{}")
            except Exception:
                ax = {}
            ax["related_root"] = {"id": rid, "note": "同形词根（两栖词形）"}
            con.execute("update entries set extra_json=?, updated_at=? where id=?",
                        (json.dumps(ax, ensure_ascii=False), ts, c["affix_id"]))
            con.execute(
                "insert into admin_log(action,target,detail,created_at) values(?,?,?,?)",
                ("entries.polyvalent_root", "entries:%s" % rid,
                 "%s 同形既有 %s:%s，建 root 并互关联 | 模板需求 %d"
                 % (f, c["affix_type"], c["affix_id"], c["need"]), ts),
            )
            created += 1

        for l in p["link"]:
            extra = {}
            try:
                extra = json.loads(con.execute("select coalesce(extra_json,'') from entries where id=?",
                                               (l["root"],)).fetchone()[0] or "{}")
            except Exception:
                extra = {}
            if extra.get("related_affix"):
                continue
            extra["polyvalent"] = True
            extra["related_affix"] = {"id": l["affix"], "type": "existing"}
            con.execute("update entries set extra_json=?, updated_at=? where id=?",
                        (json.dumps(extra, ensure_ascii=False), ts, l["root"]))
            created += 0
            linked += 1
        con.commit()
    except Exception:
        con.rollback()
        raise
    return {"roots_created": created, "existing_roots_linked": linked}


def main() -> int:
    global MIN_ROOT_LEN
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=DB)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--min-len", type=int, default=MIN_ROOT_LEN)
    args = ap.parse_args()
    if not (args.apply or args.dry_run):
        args.dry_run = True

    MIN_ROOT_LEN = args.min_len

    con = sqlite3.connect(args.db, timeout=60, isolation_level=None)
    con.row_factory = sqlite3.Row
    p = plan(con)
    report = {
        "generated_at": now(),
        "db": os.path.relpath(args.db, ROOT).replace("\\", "/"),
        "min_root_len": MIN_ROOT_LEN,
        "need_root_forms": p["need_root_forms"],
        "candidates_create": len(p["create"]),
        "candidates_link": len(p["link"]),
        "skipped": p["skipped"],
        "whitelist_sizes": p["whitelist_sizes"],
        "create_examples": [c["form"] for c in p["create"][:20]],
        "create_detail": [
            {"form": c["form"], "affix": c["affix_id"], "affix_type": c["affix_type"],
             "whitelisted_affix": c["whitelisted_affix"], "standalone_word": c["standalone_word"],
             "template_need": c["need"]}
            for c in p["create"]
        ],
    }
    if args.apply:
        if os.path.abspath(args.db) == os.path.abspath(DB):
            report["backup"] = os.path.relpath(backup_db(args.db), ROOT).replace("\\", "/")
        report.update(apply(con, p))
        report["entries_by_type_after"] = {
            r[0]: r[1] for r in con.execute("select type, count(*) from entries group by type")}
        report["words_after"] = con.execute("select count(*) from words").fetchone()[0]
        report["word_parts_after"] = con.execute("select count(*) from word_parts").fetchone()[0]
    con.close()

    with open(OUT, "w", encoding="utf-8", newline="\n") as f:
        json.dump(report, f, ensure_ascii=False, indent=1)
    print(json.dumps({k: report[k] for k in report if k != "create_detail"}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
