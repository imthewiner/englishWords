"""DXK-69 续：量出「下一批」的入口——补哪些词素能解锁多少词。

只读。口径：master 中未进 words、且 Wiktionary 词源原文有「A + B …」构词式
拼起来等于该词的词（compose 词），逐个检查其部件是否已在 entries。

回答三件事：
  1) compose 词里还差几个部件（0/1/2/3+ 分布）
  2) 只差 1 个部件的词有多少 —— 这是「补一个词素立刻解锁」的直接收益
  3) 哪些部件被差得最多（按能解锁词数排序）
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
import re  # noqa: E402

DB = os.path.join(ROOT, "data", "db", "etymology.db")
MASTER = os.path.join(ROOT, "data", "wordlists", "master.txt")
COMPOSE_RE = re.compile(
    r"[A-Za-z\u00c0-\u024f][A-Za-z\u00c0-\u024f\-]*(?:\s*\+\s*-?[A-Za-z\u00c0-\u024f][A-Za-z\u00c0-\u024f\-]*)+"
)


def compose_parts(txt: str, word: str) -> list[str] | None:
    for m in COMPOSE_RE.finditer(txt or ""):
        parts = [re.sub(r"[^A-Za-z\u00c0-\u024f]", "", s).lower() for s in m.group(0).split("+")]
        if parts and "".join(parts) == word:
            return parts
    return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=DB)
    ap.add_argument("--out", default=os.path.join(ROOT, "_work", "gap_unlock.json"))
    args = ap.parse_args()

    con = sqlite3.connect(args.db)
    con.row_factory = sqlite3.Row
    forms = set()
    for r in con.execute("select form, extra_json from entries"):
        f = str(r["form"]).strip().strip("-").lower()
        if f:
            forms.add(f)
        try:
            for v in json.loads(r["extra_json"] or "{}").get("variants", []) or []:
                v = str(v).strip().strip("-").lower()
                if v:
                    forms.add(v)
        except Exception:
            pass
    words = {str(r[0]).lower() for r in con.execute("select word from words")}
    etym = {str(r[0]).lower(): r[1] for r in con.execute(
        "select word, etymology_en from research where etymology_en is not null and etymology_en != ''")}
    with open(MASTER, encoding="utf-8") as f:
        master = [l.strip().lower() for l in f if l.strip()]
    con.close()

    cands = sorted(set(master) - words)
    dist = {0: 0, 1: 0, 2: 0, "3+": 0}
    zero_missing = []
    one_missing = []
    unlock: dict[str, list[str]] = {}
    compose_total = 0
    for w in cands:
        parts = compose_parts(etym.get(w, ""), w)
        if not parts:
            continue
        compose_total += 1
        missing = [p for p in parts if p not in forms]
        n = len(missing)
        key = 0 if n == 0 else 1 if n == 1 else 2 if n == 2 else "3+"
        dist[key] += 1
        if n == 0:
            zero_missing.append(w)
        elif n == 1:
            one_missing.append({"word": w, "compose": " + ".join(parts), "missing": missing[0]})
            unlock.setdefault(missing[0], []).append(w)

    top = sorted(unlock.items(), key=lambda kv: -len(kv[1]))[:30]
    ranked = sorted(unlock.items(), key=lambda kv: -len(kv[1]))
    curve = {}
    run = 0
    for i, (_p, ws) in enumerate(ranked, 1):
        run += len(ws)
        if i in (10, 30, 100, 300, 1000, 3000):
            curve[i] = run

    # 零缺口的 1,773 条：为什么还没发？按发布门拆一遍（只读）
    gate = {"anchor_fail": 0, "ancestor_blocked": 0, "pass_both": 0}
    gate_examples: dict[str, list[str]] = {"anchor_fail": [], "ancestor_blocked": []}
    if zero_missing:
        con2 = sqlite3.connect(args.db)
        con2.row_factory = sqlite3.Row
        import evidence_gate  # noqa: E402
        form2id: dict[str, tuple[str, str]] = {}
        for r in con2.execute("select id,type,form from entries order by case when type='root' then 0 else 1 end"):
            f = str(r["form"]).strip().strip("-").lower()
            form2id.setdefault(f, (r["id"], r["type"]))
        for w in zero_missing:
            parts = compose_parts(etym.get(w, ""), w) or []
            pieces = []
            for p in parts:
                mid, typ = form2id.get(p, (None, "link"))
                pieces.append({"surface": p, "id": mid, "type": typ})
            roots = [p for p in pieces if p["type"] == "root"]
            root = (max(roots, key=lambda p: len(p["surface"])) if roots
                    else max(pieces, key=lambda p: len(p["surface"]))).get("id") if pieces else None
            txt = etym.get(w, "")
            a_ok, _why = evidence_gate.anchor_for_entry(con2, root, txt)
            anc, _awy = evidence_gate.ancestor_guard(con2, root, txt, pieces)
            if not a_ok:
                gate["anchor_fail"] += 1
                if len(gate_examples["anchor_fail"]) < 10:
                    gate_examples["anchor_fail"].append(w)
            if anc:
                gate["ancestor_blocked"] += 1
                if len(gate_examples["ancestor_blocked"]) < 10:
                    gate_examples["ancestor_blocked"].append(w)
            if a_ok and not anc:
                gate["pass_both"] += 1
        con2.close()

    out = {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "db": os.path.relpath(args.db, ROOT).replace("\\", "/"),
        "words_published": len(words),
        "candidates": len(cands),
        "compose_total": compose_total,
        "missing_dist": {str(k): v for k, v in dist.items()},
        "zero_missing": len(zero_missing),
        "zero_missing_sample": zero_missing[:20],
        "zero_missing_gate": gate,
        "zero_missing_gate_examples": gate_examples,
        "one_missing_words": len(one_missing),
        "one_missing_distinct_parts": len(unlock),
        "unlock_curve": {str(k): v for k, v in curve.items()},
        "top_unlock_parts": [{"part": p, "words": len(ws), "examples": ws[:6]} for p, ws in top],
        "one_missing_sample": one_missing[:20],
    }
    with open(args.out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    print(json.dumps({k: out[k] for k in
                      ("words_published", "candidates", "compose_total", "missing_dist",
                       "zero_missing", "zero_missing_gate", "one_missing_words",
                       "one_missing_distinct_parts")}, ensure_ascii=False, indent=1))
    print("\ntop unlock parts:")
    for p in out["top_unlock_parts"][:12]:
        print("  %-10s %3d 词  %s" % (p["part"], p["words"], ", ".join(p["examples"][:4])))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
