"""DXK-72 G 阶段 任务2：补第二批缺部件（freq>=2、len>=2、证据必须）。

口径（维护者 2026-12-01 DXK-72 描述）：
  1) 只看「缺 1 个部件」的候选（模板路径 + 构词式路径）；
  2) 该部件在「缺 1 个部件」的词里频次 >= 2、长度 >= 2；
  3) 来源必须是 etymology_templates 参数，或 etymology_en 里的连字符形式；
  4) 类型按位置（首→prefix / 末→suffix / 中→root）；叠 DXK-68 定论：
     形式本身是 master 整词时一律建 root（避免 byte.suffix、hen.prefix 这类假词缀）。

只读默认；--apply 才写 entries（备份由发布脚本负责）。

用法：
  python scripts/fill_gap_parts2.py --dry-run
  python scripts/fill_gap_parts2.py --apply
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
import publish_templates as PT  # noqa: E402
import gap_unlock  # noqa: E402

DB = os.path.join(ROOT, "data", "db", "etymology.db")
MASTER = os.path.join(ROOT, "data", "wordlists", "master.txt")
TPL_AFFIX = os.path.join(ROOT, "_work", "tpl_affix.jsonl")
WHITELIST = os.path.join(ROOT, "_work", "affix_whitelist.json")
AFFIX_INDEX = os.path.join(ROOT, "_work", "kaikki_affix_params.json")
LANG_C = "a-z\u00c0-\u024f\u0101-\u017f"


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def load_jsonl_parts(path: str) -> dict[str, list[str]]:
    out = {}
    if not os.path.exists(path):
        return out
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                d = json.loads(line)
            except Exception:
                continue
            w = str(d.get("word", "")).lower()
            if w:
                out[w] = [str(x).strip().lower() for x in d.get("parts") or []]
    return out


def hyphen_form(form: str, txt: str) -> bool:
    low = (txt or "").lower()
    b = re.escape(form)
    return bool(re.search("(?<![" + LANG_C + "])-?" + b + "-(?![" + LANG_C + "])", low)
                or re.search("(?<![" + LANG_C + "])-" + b + "(?![" + LANG_C + "])", low))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=DB)
    ap.add_argument("--min-freq", type=int, default=2)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--out", default=os.path.join(ROOT, "_work", "gap_fill_g.json"))
    args = ap.parse_args()

    with open(MASTER, encoding="utf-8", errors="replace") as f:
        master = {l.strip().lower() for l in f if l.strip()}
    tpl_affix = load_jsonl_parts(TPL_AFFIX)
    wl = json.load(open(WHITELIST, encoding="utf-8")).get("counts") or {}
    prefix_pos, suffix_pos = set(wl.get("prefix") or {}), set(wl.get("suffix") or {})
    affix = json.load(open(AFFIX_INDEX, encoding="utf-8")) if os.path.exists(AFFIX_INDEX) else {}

    con = sqlite3.connect(args.db, timeout=60)
    con.row_factory = sqlite3.Row
    entry_of: dict[tuple[str, str], str] = {}
    forms_all: set[str] = set()
    used_ids = {str(r[0]) for r in con.execute("select id from entries")}
    P: set[str] = set()
    S: set[str] = set()
    for r in con.execute("select id,type,form,coalesce(extra_json,'') from entries"):
        fs = [str(r["form"])]
        try:
            fs += [str(v) for v in json.loads(r["extra_json"] or "{}").get("variants", []) or []]
        except Exception:
            pass
        for f in fs:
            b = re.sub(r"[^A-Za-z\u00c0-\u024f]", "", f.strip().strip("-")).lower()
            if not b:
                continue
            forms_all.add(b)
            entry_of.setdefault((b, r["type"]), r["id"])
            if r["type"] == "prefix":
                P.add(b)
            elif r["type"] == "suffix":
                S.add(b)
    words = {str(r[0]).lower() for r in con.execute("select word from words")}
    etym = {str(r[0]).lower(): (r[1] or "") for r in con.execute(
        "select word, etymology_en from research where etymology_en is not null and etymology_en != ''")}
    con.close()

    def tpl_params_of(w: str) -> set[str]:
        out: set[str] = set()
        for row in affix.get(w, []):
            out.update(row.get("params") or [])
        return out

    # ---- 收集「缺 1 个部件」 ----
    occ: dict[str, list[dict]] = collections.defaultdict(list)
    one_missing = 0
    for w in sorted(set(master) - words):
        txt = etym.get(w, "")
        tpl = tpl_affix.get(w)
        if tpl:
            pieces = []
            n = len(tpl)
            for i, p in enumerate(tpl):
                typ = PT.SINGLE_LETTER_AFFIX.get(p, "prefix" if i == 0 else "suffix" if i == n - 1 else "root")
                pieces.append((p, typ))
            miss = [(p, t) for p, t in pieces if (p, t) not in entry_of and not (t != "root" and (p, t) in entry_of)]
            if len(miss) != 1:
                continue
            one_missing += 1
            p, typ = miss[0]
            idx = [x[0] for x in pieces].index(p)
            pos = "first" if idx == 0 else "last" if idx == n - 1 else "middle"
            ev = []
            if p in tpl_params_of(w):
                ev.append("etymology_template")
            if hyphen_form(p, txt):
                ev.append("hyphen_form")
            occ[p].append({"word": w, "pos": pos, "src": "template", "need_type": typ, "evidence": ev})
            continue
        comp = gap_unlock.compose_parts(txt, w) if txt else None
        if not comp:
            continue
        miss = [p for p in comp if p not in forms_all]
        if len(miss) != 1:
            continue
        one_missing += 1
        p = miss[0]
        idx = comp.index(p)
        pos = "first" if idx == 0 else "last" if idx == len(comp) - 1 else "middle"
        ev = []
        if p in tpl_params_of(w):
            ev.append("etymology_template")
        if hyphen_form(p, txt):
            ev.append("hyphen_form")
        occ[p].append({"word": w, "pos": pos, "src": "compose", "need_type": None, "evidence": ev})

    # ---- 过滤 + 定类型 ----
    plan: list[dict] = []
    skipped = collections.Counter()
    blocked_samples: dict[str, list[str]] = collections.defaultdict(list)
    for form, rows in sorted(occ.items(), key=lambda kv: -len({r["word"] for r in kv[1]})):
        freq = len({r["word"] for r in rows})
        if freq < args.min_freq:
            skipped["频次不足"] += 1
            continue
        if len(form) < 2 or not form.isalpha():
            skipped["长度/字符不合"] += 1
            if len(blocked_samples["长度/字符不合"]) < 10:
                blocked_samples["长度/字符不合"].append(form)
            continue
        ev_c = collections.Counter(e for r in rows for e in r["evidence"])
        if not ev_c:
            skipped["无模板/连字符证据"] += 1
            if len(blocked_samples["无模板/连字符证据"]) < 10:
                blocked_samples["无模板/连字符证据"].append(form)
            continue
        pos_c = collections.Counter(r["pos"] for r in rows)
        pos = pos_c.most_common(1)[0][0]
        pos_type = {"first": "prefix", "last": "suffix", "middle": "root"}[pos]
        if form in prefix_pos and form not in suffix_pos:
            typ, type_rule = "prefix", "whitelist_prefix"
        elif form in suffix_pos and form not in prefix_pos:
            typ, type_rule = "suffix", "whitelist_suffix"
        elif form in prefix_pos and form in suffix_pos:
            typ, type_rule = pos_type, "whitelist_both_position"
        elif form in master:
            typ = "root"                     # DXK-68：整词一律 root
            type_rule = "master_root"
        else:
            typ, type_rule = pos_type, "position"
        eid = form if form not in used_ids else "%s.%s" % (form, typ)
        plan.append({
            "id": eid, "form": form, "type": typ, "type_rule": type_rule,
            "pos_type": pos_type, "df": freq, "positions": dict(pos_c),
            "src": dict(collections.Counter(r["src"] for r in rows)),
            "provenance": ",".join(sorted(ev_c)),
            "evidence_counts": dict(ev_c),
            "examples": [r["word"] for r in rows[:8]],
        })

    # ---- 解锁预测：补完后这些词是否部件齐全 ----
    planned = {p["form"]: p["type"] for p in plan}
    unlock = 0
    unlock_samples: list[str] = []
    for w in sorted(set(master) - words):
        txt = etym.get(w, "")
        tpl = tpl_affix.get(w)
        if tpl:
            n = len(tpl)
            ok = True
            for i, p in enumerate(tpl):
                typ = PT.SINGLE_LETTER_AFFIX.get(p, "prefix" if i == 0 else "suffix" if i == n - 1 else "root")
                if (p, typ) in entry_of:
                    continue
                if p in planned and planned[p] == typ:
                    continue
                ok = False
                break
            if ok and w not in words:
                unlock += 1
                if len(unlock_samples) < 10:
                    unlock_samples.append(w)
            continue
        comp = gap_unlock.compose_parts(txt, w) if txt else None
        if not comp:
            continue
        if all(p in forms_all or p in planned for p in comp):
            unlock += 1
            if len(unlock_samples) < 10:
                unlock_samples.append(w)

    out = {
        "generated_at": now(),
        "words_published": len(words),
        "one_missing_words": one_missing,
        "distinct_missing_parts": len(occ),
        "plan_count": len(plan),
        "plan_by_type": dict(collections.Counter(p["type"] for p in plan)),
        "plan_by_type_rule": dict(collections.Counter(p["type_rule"] for p in plan)),
        "plan_by_provenance": dict(collections.Counter(p["provenance"] for p in plan)),
        "skipped_parts": dict(skipped),
        "skipped_samples": dict(blocked_samples),
        "predicted_unlock_words": unlock,
        "unlock_samples": unlock_samples,
        "plan": plan,
    }

    if args.apply and plan:
        ts = now()
        added = 0
        for p in plan:
            eid = p["id"]
            if eid in used_ids:
                eid = "%s.%s" % (p["form"], p["type"])
            if eid in used_ids:
                p["skipped"] = "id 冲突"
                continue
            used_ids.add(eid)
            extra = {
                "source": "gap_fill2",
                "df": p["df"],
                "provenance": p["provenance"],
                "positions": p["positions"],
                "type_rule": p["type_rule"],
                "examples": p["examples"],
            }
            con2 = sqlite3.connect(args.db, timeout=60)
            try:
                con2.execute(
                    "insert into entries(id,type,form,display,meaning_zh,meaning_en,language,etymon,"
                    "uncertain,extra_json,family_count,status,updated_at) "
                    "values(?,?,?,?,'','','',null,0,?,0,'published',?)",
                    (eid, p["type"], p["form"], p["form"], json.dumps(extra, ensure_ascii=False), ts),
                )
                con2.execute(
                    "insert into admin_log(action,target,detail,created_at) values(?,?,?,?)",
                    ("entries.gap_fill2", "entries#%s" % eid,
                     "%s(%s) df=%d rule=%s provenance=%s positions=%s"
                     % (p["form"], p["type"], p["df"], p["type_rule"], p["provenance"], p["positions"]), ts),
                )
                con2.commit()
                added += 1
            finally:
                con2.close()
        out["entries_added"] = added
        con3 = sqlite3.connect(args.db)
        out["entries_after"] = con3.execute("select count(*) from entries").fetchone()[0]
        con3.close()

    with open(args.out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    print(json.dumps({k: out[k] for k in
                      ("one_missing_words", "distinct_missing_parts", "plan_count", "plan_by_type",
                       "plan_by_type_rule", "plan_by_provenance", "skipped_parts",
                       "predicted_unlock_words", "entries_added", "entries_after") if k in out},
                     ensure_ascii=False, indent=1))
    print("\n计划样例（前 25）：")
    for p in plan[:25]:
        print("  %-14s %-7s rule=%-12s df=%-3d %-28s %s" % (
            p["form"], p["type"], p["type_rule"], p["df"], str(p["positions"]), ",".join(p["examples"][:4])))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
