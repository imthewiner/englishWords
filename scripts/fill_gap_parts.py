"""DXK-71 Task B：为「只差 1 个部件」的 compose 候选补词素条目。

口径（维护者 2026-12-01，DXK-71 描述 + DXK-68 纠正）：
  1) 统计缺失部件频次，取 top 100（词形 / 出现次数 / 可解锁词数）；
  2) 频次 >=3 且长度 >=2 的部件建条，来源必须是 etymology_templates 参数
     或 etymology_en 里的连字符形式，provenance 落 extra_json；
  3) 类型：按所在位置（首→prefix / 末→suffix / 中→root），
     但 kaikki POS 有明确标注时以标注为准；形式本身是 master 整词且无词缀标注时
     一律建 root（DXK-68 定的规则，避免再造 back.suffix 这类假词缀）。

用法：
  python scripts/fill_gap_parts.py --dry-run
  python scripts/fill_gap_parts.py --apply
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
import gap_unlock  # noqa: E402

DB = os.path.join(ROOT, "data", "db", "etymology.db")
MASTER = os.path.join(ROOT, "data", "wordlists", "master.txt")
WHITELIST = os.path.join(ROOT, "_work", "affix_whitelist.json")
AFFIX_INDEX = os.path.join(ROOT, "_work", "kaikki_affix_params.json")
BACKUP_DIR = os.path.join(ROOT, "_work", "backups")


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def load_whitelist() -> tuple[set[str], set[str]]:
    d = json.load(open(WHITELIST, encoding="utf-8"))
    counts = d.get("counts") or {}
    return set(counts.get("prefix") or {}), set(counts.get("suffix") or {})


def load_affix_index() -> dict[str, list[dict]]:
    if not os.path.exists(AFFIX_INDEX):
        return {}
    with open(AFFIX_INDEX, encoding="utf-8") as f:
        return json.load(f)


def form_set(con) -> set[str]:
    out = set()
    for r in con.execute("select form, extra_json from entries"):
        f = str(r[0]).strip().strip("-").lower()
        if f:
            out.add(f)
        try:
            for v in json.loads(r[1] or "{}").get("variants", []) or []:
                v = str(v).strip().strip("-").lower()
                if v:
                    out.add(v)
        except Exception:
            pass
    return out


def hyphen_form(form: str, txt: str) -> bool:
    L = "a-z\u00c0-\u024f\u0101-\u017f"
    low = (txt or "").lower()
    b = re.escape(form)
    return bool(re.search("(?<![" + L + "])-?" + b + "-(?![" + L + "])", low)
                or re.search("(?<![" + L + "])-" + b + "(?![" + L + "])", low))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=DB)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--min-freq", type=int, default=3)
    ap.add_argument("--out", default=os.path.join(ROOT, "_work", "gap_fill.json"))
    args = ap.parse_args()

    con = sqlite3.connect(args.db, timeout=60)
    con.row_factory = sqlite3.Row
    forms_now = form_set(con)
    words = {str(r[0]).lower() for r in con.execute("select word from words")}
    etym = {str(r[0]).lower(): (r[1] or "") for r in con.execute(
        "select word, etymology_en from research where etymology_en is not null and etymology_en != ''")}
    with open(MASTER, encoding="utf-8") as f:
        master = {l.strip().lower() for l in f if l.strip()}
    prefix_pos, suffix_pos = load_whitelist()
    affix = load_affix_index()

    cands = sorted(set(master) - words)
    occ: dict[str, list[dict]] = collections.defaultdict(list)
    one_missing = 0
    for w in cands:
        parts = gap_unlock.compose_parts(etym.get(w, ""), w)
        if not parts:
            continue
        miss = [p for p in parts if p not in forms_now]
        if len(miss) != 1:
            continue
        one_missing += 1
        m = miss[0]
        idx = parts.index(m)
        pos = "first" if idx == 0 else ("last" if idx == len(parts) - 1 else "middle")
        txt = etym.get(w, "")
        ev = []
        if hyphen_form(m, txt):
            ev.append("hyphen_form")
        if m in {p for row in affix.get(w, []) for p in row["params"]}:
            ev.append("etymology_template")
        occ[m].append({"word": w, "compose": parts, "pos": pos, "evidence": ev})

    ranked = sorted(occ.items(), key=lambda kv: -len(kv[1]))
    top100 = [{"form": f, "count": len(rows),
               "unlock_words": len({r["word"] for r in rows}),
               "positions": dict(collections.Counter(r["pos"] for r in rows)),
               "with_evidence": sum(1 for r in rows if r["evidence"]),
               "examples": [r["word"] for r in rows[:6]]}
              for f, rows in ranked[:100]]

    plan: list[dict] = []
    skipped = collections.Counter()
    for form, rows in ranked:
        if len(rows) < args.min_freq:
            skipped["频次不足"] += len(rows)
            continue
        if len(form) < 2:
            skipped["长度不足"] += len(rows)
            continue
        pos_c = collections.Counter(r["pos"] for r in rows)
        pos = pos_c.most_common(1)[0][0]
        ev_c = collections.Counter(e for r in rows for e in r["evidence"])
        if not ev_c:
            skipped["无模板/连字符证据"] += len(rows)
            continue
        provenance = "etymology_template" if ev_c.get("etymology_template") else "hyphen_form"
        pos_type = {"first": "prefix", "last": "suffix", "middle": "root"}[pos]
        if form in master:
            # DXK-68：master 整词优先当 root，避免再造 back.suffix 这类假词缀
            typ = "root"
        elif form in prefix_pos and form not in suffix_pos:
            typ = "prefix"
        elif form in suffix_pos and form not in prefix_pos:
            typ = "suffix"
        elif form in prefix_pos and form in suffix_pos:
            typ = pos_type
        else:
            # 无 POS 词缀标注的形式一律按 root 建，禁用位置推断造词缀（DXK-68）
            typ = "root"
        plan.append({
            "id": form, "type": typ, "form": form,
            "pos_type": pos_type,
            "df": len({r["word"] for r in rows}),
            "provenance": provenance,
            "positions": dict(pos_c),
            "evidence_counts": dict(ev_c),
            "examples": [r["word"] for r in rows[:8]],
        })

    out = {
        "generated_at": now(),
        "words_published": len(words),
        "one_missing_words": one_missing,
        "distinct_missing_parts": len(occ),
        "top100": top100,
        "plan_count": len(plan),
        "plan_by_type": dict(collections.Counter(p["type"] for p in plan)),
        "plan_by_provenance": dict(collections.Counter(p["provenance"] for p in plan)),
        "plan": plan,
        "skipped_words": dict(skipped),
    }

    if args.apply and plan:
        os.makedirs(BACKUP_DIR, exist_ok=True)
        dst = os.path.join(BACKUP_DIR,
                           "etymology.db.bak-" + datetime.now().strftime("%Y%m%d-%H%M%S"))
        shutil.copy2(args.db, dst)
        out["backup"] = os.path.relpath(dst, ROOT).replace("\\", "/")
        ts = now()
        used = {i for (i,) in con.execute("select id from entries")}
        added = 0
        for p in plan:
            eid = p["id"] if p["id"] not in used else "%s.%s" % (p["id"], p["type"])
            if eid in used:
                p["skipped"] = "id 冲突"
                continue
            used.add(eid)
            extra = {
                "source": "gap_fill",
                "df": p["df"],
                "provenance": p["provenance"],
                "positions": p["positions"],
                "examples": p["examples"],
            }
            con.execute(
                "insert into entries(id,type,form,display,meaning_zh,meaning_en,language,etymon,"
                "uncertain,extra_json,family_count,status,updated_at) "
                "values(?,?,?,?,'','','',null,0,?,0,'published',?)",
                (eid, p["type"], p["form"], p["form"],
                 json.dumps(extra, ensure_ascii=False), ts),
            )
            con.execute(
                "insert into admin_log(action,target,detail,created_at) values(?,?,?,?)",
                ("entries.gap_fill", "entries#%s" % eid,
                 "%s(%s) df=%d provenance=%s positions=%s"
                 % (p["form"], p["type"], p["df"], p["provenance"], p["positions"]), ts),
            )
            added += 1
        con.commit()
        out["entries_added"] = added
        out["entries_after"] = con.execute("select count(*) from entries").fetchone()[0]

    with open(args.out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    print(json.dumps({k: out[k] for k in
                      ("one_missing_words", "distinct_missing_parts", "plan_count",
                       "plan_by_type", "plan_by_provenance", "skipped_words",
                       "entries_added", "entries_after") if k in out},
                     ensure_ascii=False, indent=1))
    print("\ntop 15 缺失部件：")
    for t in top100[:15]:
        print("  %-14s %4d 词  %s  ev=%d" % (
            t["form"], t["unlock_words"], t["positions"], t["with_evidence"]))
    con.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
