"""DXK-74 I 阶段 任务1+2 度量：structure_fail 逐门定位 + no_morpheme 缺部件计划。

只读，不写库。产出：

  _work/i_structure_fail.json   3,294 条逐条门项 + 每门 5 条例子
  _work/i_no_morpheme.json      7,380 条缺部件频次 / 证据类型 / 拟建条目计划

用法：python scripts/pool_digest.py
"""
from __future__ import annotations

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
import gap_unlock  # noqa: E402
import research  # noqa: E402
import uncaptured_report as U  # noqa: E402

DB = os.path.join(ROOT, "data", "db", "etymology.db")
WORK = os.path.join(ROOT, "_work")
MASTER = os.path.join(ROOT, "data", "wordlists", "master.txt")
WHITELIST = os.path.join(ROOT, "_work", "affix_whitelist.json")
LANG_C = "a-z\u00c0-\u024f\u0101-\u017f"
COMPOSE_RE = re.compile(
    r"[A-Za-z\u00c0-\u024f][A-Za-z\u00c0-\u024f\-]*"
    r"(?:\s*\+\s*-?[A-Za-z\u00c0-\u024f][A-Za-z\u00c0-\u024f\-]*)+"
)


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def hyphen_form(form: str, txt: str) -> bool:
    low = (txt or "").lower()
    b = re.escape(form)
    return bool(
        re.search("(?<![" + LANG_C + "])-?" + b + "-(?![" + LANG_C + "])", low)
        or re.search("(?<![" + LANG_C + "])-" + b + "(?![" + LANG_C + "])", low)
    )


def compose_parts(txt: str, word: str) -> list[str] | None:
    for m in COMPOSE_RE.finditer(txt or ""):
        raw = [x.strip() for x in m.group(0).split("+")]
        parts = [re.sub(r"[^A-Za-z\u00c0-\u024f]", "", x).lower() for x in raw]
        if not parts or any(not p for p in parts) or "".join(parts) != word:
            continue
        if any(len(x.lstrip("-")) > 1 and x.lstrip("-")[:1].isupper() for x in raw):
            continue
        return parts
    return None


def _proper_compose(txt: str, word: str) -> bool:
    """构词式里含大写专名构件（Mac- + Adam）→ 不作为词素证据。"""
    for m in COMPOSE_RE.finditer(txt or ""):
        raw = [x.strip() for x in m.group(0).split("+")]
        parts = [re.sub(r"[^A-Za-z\u00c0-\u024f]", "", x).lower() for x in raw]
        if not parts or any(not p for p in parts) or "".join(parts) != word:
            continue
        return any(len(x.lstrip("-")) > 1 and x.lstrip("-")[:1].isupper() for x in raw)
    return False


def type_for(form: str, pos: str, master: set[str], P: set[str], S: set[str]) -> tuple[str, str]:
    """按证据定类型：白名单优先；master 整词一律 root；否则按位置。"""
    if form in P and form not in S:
        return "prefix", "whitelist_prefix"
    if form in S and form not in P:
        return "suffix", "whitelist_suffix"
    if form in master:
        return "root", "master_root"
    # 非整词、非白名单：中部/首部一律 root（保证 ≥1 root，且首段取 root 不冲突）
    return "root", "position_root"


def main() -> int:
    import argparse

    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=DB)
    ap.add_argument("--sf-out", default=os.path.join(WORK, "i_structure_fail.json"))
    ap.add_argument("--nm-out", default=os.path.join(WORK, "i_no_morpheme.json"))
    args = ap.parse_args()
    con = sqlite3.connect(args.db, timeout=60)
    con.row_factory = sqlite3.Row
    ent = B.Entries(con)
    words = {str(r[0]).lower() for r in con.execute("select word from words")}
    etym = {str(r[0]).lower(): (r[1] or "") for r in con.execute(
        "select word, etymology_en from research where etymology_en is not null and etymology_en != ''")}
    con.close()

    master = B.load_master()
    tpl_affix = B.load_jsonl_parts(B.TPL_AFFIX)
    compounds = set(B.load_jsonl_parts(B.TPL_COMPOUND))
    affix = B.load_affix_index()
    wl = json.load(open(WHITELIST, encoding="utf-8")) if os.path.exists(WHITELIST) else {}
    wc = wl.get("counts") or {}
    P, S = set(wc.get("prefix") or {}), set(wc.get("suffix") or {})

    def tpl_params_of(w: str) -> set[str]:
        out: set[str] = set()
        for row in affix.get(w, []):
            out.update(row.get("params") or [])
        return out

    def is_free_compound(pieces: list[dict]) -> bool:
        return sum(1 for p in pieces if p.get("type") == "root"
                   and str(p.get("surface", "")) in master
                   and str(p.get("surface", "")) not in (P | S)) >= 2

    candidates = sorted(master - words)
    sf_by_gate: dict[str, list[dict]] = collections.defaultdict(list)
    nm_rows: list[dict] = []
    nm_missing: dict[str, list[dict]] = collections.defaultdict(list)

    for w in candidates:
        txt = etym.get(w, "")
        if not txt.strip():
            continue
        tpl = tpl_affix.get(w)
        comp = gap_unlock.compose_parts(txt, w)
        if not tpl and not comp:
            continue
        compound = w in compounds
        if tpl:
            pieces = B.seg_pieces(ent, w, tpl, "template")
            miss = [p["surface"] for p in pieces if not p.get("id")]
            if miss:
                nm_rows.append({"word": w, "src": "template", "parts": tpl, "missing": miss,
                                "cover": " + ".join(tpl)})
                for p in miss:
                    nm_missing[p].append({"word": w, "pos": _pos(tpl, p), "src": "template"})
                continue
            if compound:
                sf_by_gate["复合型（政策：不进 words）"].append(
                    {"word": w, "gate": "复合型（政策：不进 words）", "parts": tpl, "root": ""})
                continue
            if is_free_compound(pieces):
                sf_by_gate["复合型（政策：不进 words）"].append(
                    {"word": w, "gate": "复合型（政策：不进 words）",
                     "parts": [p["surface"] for p in pieces], "root": ""})
                continue
            gate = B.gate_split(ent, w, pieces, txt, tpl_params_of(w), compound)
            if gate:
                sf_by_gate[U.gate_key(gate)].append(
                    {"word": w, "gate": gate, "parts": tpl,
                     "root": _root(pieces)})
            continue

        miss = [p for p in comp if p not in ent.form_cands]
        if miss:
            proper = _proper_compose(txt, w)
            nm_rows.append({"word": w, "src": "compose", "parts": comp, "missing": miss,
                            "cover": " + ".join(comp), "proper": proper})
            if not proper:
                for p in miss:
                    nm_missing[p].append({"word": w, "pos": _pos(comp, p), "src": "compose"})
            continue
        if compound:
            sf_by_gate["复合型（政策：不进 words）"].append(
                {"word": w, "gate": "复合型（政策：不进 words）", "parts": comp, "root": ""})
            continue
        pieces = B.seg_pieces(ent, w, comp, "compose")
        if is_free_compound(pieces):
            sf_by_gate["复合型（政策：不进 words）"].append(
                {"word": w, "gate": "复合型（政策：不进 words）",
                 "parts": [p["surface"] for p in pieces], "root": ""})
            continue
        gate = B.gate_split(ent, w, pieces, txt, tpl_params_of(w), compound, compose_evidence=True)
        if gate:
            sf_by_gate[U.gate_key(gate)].append(
                {"word": w, "gate": gate, "parts": comp, "root": _root(pieces)})

    sf_total = sum(len(v) for v in sf_by_gate.values())

    # ---- no_morpheme 缺部件计划 ----
    plan: list[dict] = []
    skipped = collections.Counter()
    skipped_samples: dict[str, list[str]] = collections.defaultdict(list)
    for form, rows in sorted(nm_missing.items(), key=lambda kv: -len({r["word"] for r in kv[1]})):
        freq = len({r["word"] for r in rows})
        if len(form) < 2 or not form.isalpha():
            skipped["长度/字符不合"] += 1
            if len(skipped_samples["长度/字符不合"]) < 10:
                skipped_samples["长度/字符不合"].append(form)
            continue
        pos_c = collections.Counter(r["pos"] for r in rows)
        pos = pos_c.most_common(1)[0][0]
        typ, rule = type_for(form, pos, master, P, S)
        ev = collections.Counter()
        for r in rows:
            txt = etym.get(r["word"], "")
            if hyphen_form(form, txt):
                ev["hyphen_form"] += 1
            if form in tpl_params_of(r["word"]):
                ev["etymology_template"] += 1
            if form in (compose_parts(txt, r["word"]) or []):
                ev["text_expression"] += 1
        if not ev:
            skipped["无证据"] += 1
            continue
        plan.append({
            "form": form, "type": typ, "type_rule": rule,
            "df": freq, "positions": dict(pos_c),
            "provenance": ",".join(sorted(ev)),
            "evidence": dict(ev),
            "examples": sorted({r["word"] for r in rows})[:6],
        })

    out_sf = {
        "generated_at": now(),
        "words_published": len(words),
        "structure_fail_total": sf_total,
        "gates": {k: {"count": len(v), "examples": [r["word"] for r in v[:5]]}
                  for k, v in sorted(sf_by_gate.items(), key=lambda kv: -len(kv[1]))},
        "rows": [r for v in sf_by_gate.values() for r in v],
    }
    out_nm = {
        "generated_at": now(),
        "words_published": len(words),
        "no_morpheme_total": len(nm_rows),
        "by_src": dict(collections.Counter(r["src"] for r in nm_rows)),
        "proper_name_rows": sum(1 for r in nm_rows if r.get("proper")),
        "missing_count_dist": dict(collections.Counter(
            "1" if len(r["missing"]) == 1 else "2" if len(r["missing"]) == 2 else "3+"
            for r in nm_rows)),
        "distinct_missing_parts": len(nm_missing),
        "plan_count": len(plan),
        "plan_by_type": dict(collections.Counter(p["type"] for p in plan)),
        "plan_by_rule": dict(collections.Counter(p["type_rule"] for p in plan)),
        "plan_by_provenance": dict(collections.Counter(p["provenance"] for p in plan)),
        "plan_by_df": dict(collections.Counter(min(p["df"], 10) for p in plan)),
        "skipped": dict(skipped),
        "skipped_samples": {k: v for k, v in skipped_samples.items()},
        "plan": plan,
        "rows": nm_rows,
    }
    os.makedirs(WORK, exist_ok=True)
    for name, obj in ((args.sf_out, out_sf), (args.nm_out, out_nm)):
        with open(name, "w", encoding="utf-8", newline="\n") as f:
            json.dump(obj, f, ensure_ascii=False, indent=2)

    print(json.dumps({
        "structure_fail_total": sf_total,
        "gates": {k: v["count"] for k, v in out_sf["gates"].items()},
        "no_morpheme_total": len(nm_rows),
        "by_src": out_nm["by_src"],
        "missing_count_dist": out_nm["missing_count_dist"],
        "distinct_missing_parts": len(nm_missing),
        "plan_count": len(plan),
        "plan_by_type": out_nm["plan_by_type"],
        "plan_by_rule": out_nm["plan_by_rule"],
        "plan_by_provenance": out_nm["plan_by_provenance"],
        "skipped": dict(skipped),
    }, ensure_ascii=False, indent=1))
    return 0


def _pos(parts: list[str], p: str) -> str:
    i = parts.index(p)
    return "first" if i == 0 else "last" if i == len(parts) - 1 else "middle"


def _root(pieces: list[dict]) -> str:
    roots = [p for p in pieces if p.get("type") == "root"]
    return max(roots, key=lambda p: len(p["surface"]))["surface"] if roots else ""


if __name__ == "__main__":
    raise SystemExit(main())
