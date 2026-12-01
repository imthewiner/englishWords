"""用 kaikki 词缀白名单纠正 entries 里误定型的词缀条目（DXK-68）。

判定规则（维护者 2026-12-01 定）：
  对每条 type ∈ {prefix, suffix} 的条目，取 form 与其 extra_json.variants 归一后的词形：
  1. 任一词形在 kaikki 白名单（prefix / suffix / combining）里 → 不动。
  2. 全部词形都不在白名单，且有词形是 master.txt 里的独立词 → 改为 root。
     同形已有 root 条目 → 合并到那条（改 word_parts 指针），不留同形重复。
  3. 其余（不在白名单、也不是独立词，如 hymeno-/viti- 这类黏着形式）→ 不动。

边界（维护者 2026-12-01）：
  - 不动 words；不动 word_parts 的 surface / start_pos / end_pos / 行数 / 键集合。
  - word_parts.kind 与 morpheme_id 只在「该行指向的条目类型被纠正」时同步改，
    否则 validate_parts 会报「(surface, kind) 在 entries 找不到同类型条目」。
  - 单写库：BEGIN IMMEDIATE。

产物：
  _work/reclassify_affixes.json   统计 + 全量改动清单
  _work/affix_retype.tsv          逐条 (id, 原类型, 新类型/合并目标, 是否独立词)

用法
  python scripts/reclassify_affixes.py --dry-run
  python scripts/reclassify_affixes.py --apply
  python scripts/reclassify_affixes.py --apply --no-kind-sync   # 只改 entries，不同步 word_parts.kind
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
BACKUP_DIR = os.path.join(ROOT, "_work", "backups")
OUT_JSON = os.path.join(ROOT, "_work", "reclassify_affixes.json")
OUT_TSV = os.path.join(ROOT, "_work", "affix_retype.tsv")


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def bare_form(form: str) -> str:
    s = str(form or "").strip().lower().strip("-")
    m = re.match(r"[^\W\d_]+", s)
    return m.group(0) if m else ""


def load_master() -> set[str]:
    with open(MASTER, encoding="utf-8", errors="replace") as f:
        return {l.strip().lower() for l in f if l.strip()}


def load_whitelist() -> dict[str, set[str]]:
    if not os.path.exists(WHITELIST):
        raise SystemExit("缺少 %s；先跑 python scripts/build_affix_whitelist.py" % WHITELIST)
    with open(WHITELIST, encoding="utf-8") as f:
        data = json.load(f)
    counts = data["counts"]
    return {k: set(v) for k, v in counts.items()}


def variants_of(extra: str) -> list[str]:
    try:
        return [bare_form(v) for v in (json.loads(extra or "{}").get("variants") or []) if bare_form(v)]
    except Exception:
        return []


def plan(con: sqlite3.Connection) -> dict:
    wl = load_whitelist()
    evidence = wl.get("prefix", set()) | wl.get("suffix", set()) | wl.get("combining", set())
    master = load_master()

    ents = [
        dict(id=r[0], type=r[1], form=r[2], fc=r[3], extra=r[4], status=r[5])
        for r in con.execute(
            "select id, type, form, coalesce(family_count,0), coalesce(extra_json,''), "
            "coalesce(status,'') from entries"
        )
    ]
    affixes = [e for e in ents if e["type"] in ("prefix", "suffix")]
    roots: dict[str, str] = {}
    for e in ents:
        if e["type"] != "root":
            continue
        for f in [bare_form(e["form"])] + variants_of(e["extra"]):
            if f:
                roots.setdefault(f, e["id"])

    kept_evidence, kept_bound, convert = [], [], []
    for e in affixes:
        forms = [bare_form(e["form"])] + variants_of(e["extra"])
        forms = [f for f in forms if f]
        hit = sorted({t for f in forms for t in ("prefix", "suffix", "combining")
                      if f in wl.get(t, set())})
        if hit:
            kept_evidence.append({**e, "bare": forms[0], "evidence_types": hit})
        elif any(f in master for f in forms):
            convert.append({**e, "bare": bare_form(e["form"]), "standalone": sorted(
                f for f in forms if f in master)})
        else:
            kept_bound.append({**e, "bare": forms[0] if forms else ""})

    # 合并目标：优先已有 root 条目；同形多条待改时，保留引用最多的那条当存活条目
    by_bare = collections.defaultdict(list)
    for e in convert:
        by_bare[e["bare"]].append(e)

    retag, merge = [], []
    for bare, group in by_bare.items():
        existing = roots.get(bare)
        if existing and all(e["id"] != existing for e in group):
            for e in group:
                merge.append({**e, "target": existing})
            continue
        group = sorted(group, key=lambda e: (-e["fc"], e["id"]))
        retag.append({**group[0], "target": group[0]["id"]})
        for e in group[1:]:
            merge.append({**e, "target": group[0]["id"]})

    return {
        "affix_total": len(affixes),
        "kept_evidence": kept_evidence,
        "kept_bound": kept_bound,
        "convert": convert,
        "retag": retag,
        "merge": merge,
        "whitelist_sizes": {k: len(v) for k, v in wl.items()},
        "master_words": len(master),
    }


def wp_impact(con: sqlite3.Connection, ids: list[str]) -> dict:
    if not ids:
        return {"rows": 0, "by_kind": {}}
    ph = ",".join("?" * len(ids))
    rows = con.execute(
        "select morpheme_id, kind, count(*) from word_parts where morpheme_id in (%s) "
        "group by morpheme_id, kind" % ph, ids
    ).fetchall()
    return {
        "rows": sum(r[2] for r in rows),
        "by_kind": dict(collections.Counter({r[1]: r[2] for r in rows})),
        "detail": [(r[0], r[1], r[2]) for r in rows],
    }


def backup_db() -> str:
    os.makedirs(BACKUP_DIR, exist_ok=True)
    dst = os.path.join(BACKUP_DIR, "etymology.db.retype-" + datetime.now().strftime("%Y%m%d-%H%M%S"))
    shutil.copy2(DB, dst)
    return dst


def apply(con: sqlite3.Connection, p: dict, kind_sync: bool) -> dict:
    ts = now()
    con.execute("BEGIN IMMEDIATE")
    retagged = merged_rows = kind_only = 0
    banned_prev: dict[str, set[str]] = collections.defaultdict(set)
    try:
        for e in p["retag"]:
            extra = {}
            try:
                extra = json.loads(e["extra"] or "{}")
            except Exception:
                extra = {}
            extra["retype"] = {
                "from": e["type"],
                "to": "root",
                "source": "kaikki_whitelist",
                "standalone": e["standalone"],
                "at": ts,
            }
            con.execute(
                "update entries set type='root', extra_json=?, updated_at=? where id=?",
                (json.dumps(extra, ensure_ascii=False), ts, e["id"]),
            )
            banned_prev[e["id"]].add(e["type"])
            con.execute(
                "insert into admin_log(action,target,detail,created_at) values(?,?,?,?)",
                ("entries.retype", "entries:%s" % e["id"],
                 "%s -> root | kaikki 白名单无证据 | standalone=%s"
                 % (e["type"], ",".join(e["standalone"])), ts),
            )
            retagged += 1

        for e in p["merge"]:
            if kind_sync:
                n = con.execute(
                    "update word_parts set morpheme_id=?, kind='root' where morpheme_id=?",
                    (e["target"], e["id"]),
                ).rowcount
                merged_rows += n
            else:
                con.execute(
                    "update word_parts set morpheme_id=? where morpheme_id=?", (e["target"], e["id"])
                )
            con.execute("delete from entries where id=?", (e["id"],))
            con.execute(
                "insert into admin_log(action,target,detail,created_at) values(?,?,?,?)",
                ("entries.merge_root", "entries:%s" % e["id"],
                 "并入 %s | 原类型 %s | kaikki 白名单无证据 | standalone=%s"
                 % (e["target"], e["type"], ",".join(e["standalone"])), ts),
            )

        if kind_sync:
            for e in p["retag"]:
                n = con.execute(
                    "update word_parts set kind='root' where morpheme_id=?", (e["id"],)
                ).rowcount
                kind_only += n

        # family_count 重算：被并入的目标 + 改型条目
        touched = {e["target"] for e in p["merge"]} | {e["id"] for e in p["retag"]}
        for mid in touched:
            con.execute(
                "update entries set family_count=(select count(distinct word_id) from word_parts "
                "where morpheme_id=entries.id) where id=?",
                (mid,),
            )
        con.commit()
    except Exception:
        con.rollback()
        raise
    return {
        "retagged": retagged,
        "merged": len(p["merge"]),
        "word_parts_kind_only_rows": kind_only,
        "word_parts_morpheme_repoint_rows": merged_rows,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--no-kind-sync", action="store_true",
                    help="只改 entries，不同步 word_parts.kind（会让 validate_parts 报角色缺失）")
    args = ap.parse_args()
    if not (args.apply or args.dry_run):
        args.dry_run = True

    con = sqlite3.connect(DB, timeout=60, isolation_level=None)
    con.row_factory = sqlite3.Row
    p = plan(con)

    retag_ids = [e["id"] for e in p["retag"]]
    merge_ids = [e["id"] for e in p["merge"]]
    imp = wp_impact(con, retag_ids + merge_ids)

    merge_ids = {e["id"] for e in p["merge"]}
    target_of = {e["id"]: e["target"] for e in p["merge"]}
    target_of.update({e["id"]: e["target"] for e in p["retag"]})

    report = {
        "generated_at": now(),
        "whitelist_sizes": p["whitelist_sizes"],
        "master_words": p["master_words"],
        "affix_entries_before": p["affix_total"],
        "kept_whitelist": len(p["kept_evidence"]),
        "kept_bound_no_evidence": len(p["kept_bound"]),
        "convert": len(p["convert"]),
        "convert_by_type": dict(collections.Counter(e["type"] for e in p["convert"])),
        "retag_in_place": len(p["retag"]),
        "retag_by_type": dict(collections.Counter(e["type"] for e in p["retag"])),
        "merge_into_existing_root": len(p["merge"]),
        "merge_by_type": dict(collections.Counter(e["type"] for e in p["merge"])),
        "word_parts_rows_referencing_converted": imp["rows"],
        "convert_examples": [
            {"id": e["id"], "from": e["type"], "bare": e["bare"],
             "standalone": e["standalone"], "family_count": e["fc"],
             "action": "merge->%s" % target_of[e["id"]] if e["id"] in merge_ids else "retag"}
            for e in p["convert"][:10]
        ],
        "kept_bound_examples": [e["id"] for e in p["kept_bound"][:15]],
        "merge_list": [{"id": e["id"], "from": e["type"], "target": e["target"],
                        "family_count": e["fc"]} for e in p["merge"]],
        "changes": [
            {"id": e["id"], "from": e["type"], "to": "root",
             "action": "merge->%s" % target_of[e["id"]] if e["id"] in merge_ids else "retag",
             "standalone": e["standalone"], "family_count": e["fc"]}
            for e in p["convert"]
        ],
    }

    if args.apply:
        report["backup"] = os.path.relpath(backup_db(), ROOT).replace("\\", "/")
        report.update(apply(con, p, not args.no_kind_sync))
        report["entries_after"] = con.execute("select count(*) from entries").fetchone()[0]
        report["entries_by_type_after"] = {
            r[0]: r[1] for r in con.execute("select type, count(*) from entries group by type")
        }
        report["words_after"] = con.execute("select count(*) from words").fetchone()[0]
        report["word_parts_after"] = con.execute("select count(*) from word_parts").fetchone()[0]

    con.close()
    os.makedirs(os.path.dirname(OUT_JSON), exist_ok=True)
    with open(OUT_JSON, "w", encoding="utf-8", newline="\n") as f:
        json.dump(report, f, ensure_ascii=False, indent=1)
    target_of = {e["id"]: e["target"] for e in p["merge"]}
    target_of.update({e["id"]: e["target"] for e in p["retag"]})
    with open(OUT_TSV, "w", encoding="utf-8", newline="\n") as f:
        f.write("id\tfrom\tto\taction\tstandalone\tfamily_count\n")
        for e in p["convert"]:
            tgt = target_of.get(e["id"], e["id"])
            act = "merge->%s" % tgt if e["id"] in merge_ids else "retag"
            f.write("%s\t%s\troot\t%s\t%s\t%d\n"
                    % (e["id"], e["type"], act, ",".join(e["standalone"]), e["fc"]))

    print(json.dumps({k: report[k] for k in report
                      if k not in ("convert_examples", "kept_bound_examples", "merge_list", "changes")},
                     ensure_ascii=False, indent=1))
    print("\n10 例改型：")
    for e in report["convert_examples"]:
        print("  %-18s %-8s -> %-24s fc=%d" % (e["id"], e["from"], e["action"], e["family_count"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
