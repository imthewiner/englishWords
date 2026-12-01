"""对已发布 words 复跑结构门（只读）：查已发布数据是否满足当前 gate_split 口径。

用途：DXK-74 发现 publish_etym_compose.plan_publish 只查「拼接/root/残留」，
不查锚定、整词祖先、位置类型；本脚本量出已发布数据里有多少条其实过不了完整门。

用法：python scripts/audit_published_gate.py [--db ...] [--out ...]
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import re
import sqlite3
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import blocked_after_f as B  # noqa: E402

DB = os.path.join(ROOT, "data", "db", "etymology.db")
COMPOSE_RE = re.compile(
    r"[A-Za-z\u00c0-\u024f][A-Za-z\u00c0-\u024f\-]*"
    r"(?:\s*\+\s*-?[A-Za-z\u00c0-\u024f][A-Za-z\u00c0-\u024f\-]*)+"
)


def has_compose(word: str, txt: str) -> bool:
    for m in COMPOSE_RE.finditer(txt or ""):
        parts = [re.sub(r"[^A-Za-z\u00c0-\u024f]", "", x).lower() for x in m.group(0).split("+")]
        if parts and all(parts) and "".join(parts) == word:
            return True
    return False


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=DB)
    ap.add_argument("--out", default=os.path.join(ROOT, "_work", "published_gate_audit.json"))
    args = ap.parse_args()

    con = sqlite3.connect(args.db, timeout=60)
    con.row_factory = sqlite3.Row
    ent = B.Entries(con)
    etym = {str(r[0]).lower(): (r[1] or "") for r in con.execute(
        "select word, etymology_en from research")}
    affix = B.load_affix_index()
    compounds = set(B.load_jsonl_parts(B.TPL_COMPOUND))

    def tpl_params_of(w: str) -> set[str]:
        out: set[str] = set()
        for row in affix.get(w, []):
            out.update(row.get("params") or [])
        return out

    rows = list(con.execute(
        "select w.id, w.word, wp.surface, wp.kind from words w "
        "join word_parts wp on wp.word_id = w.id order by w.id, wp.seq"))
    con.close()

    by_word: dict[int, dict] = {}
    for r in rows:
        rec = by_word.setdefault(r["id"], {"word": r["word"], "pieces": []})
        rec["pieces"].append({"surface": r["surface"], "type": r["kind"], "id": None})

    fails: collections.Counter = collections.Counter()
    examples: dict[str, list[str]] = collections.defaultdict(list)
    failed_rows: list[dict] = []
    for rec in by_word.values():
        w = rec["word"]
        for p in rec["pieces"]:
            cands = ent.form_cands.get(p["surface"].lower(), [])
            for cid, ct in cands:
                if ct == p["type"]:
                    p["id"] = cid
                    break
            if not p["id"] and cands:
                p["id"] = cands[0][0]
        g = B.gate_split(ent, w, rec["pieces"], etym.get(w, ""), tpl_params_of(w), w in compounds,
                            compose_evidence=has_compose(w, etym.get(w, "")))
        if g:
            key = g.split("：")[0]
            fails[key] += 1
            if len(examples[key]) < 8:
                examples[key].append(w)
            failed_rows.append({"word": w, "gate": g,
                                "parts": [p["surface"] for p in rec["pieces"]]})

    out = {
        "db": os.path.relpath(args.db, ROOT).replace("\\", "/"),
        "words": len(by_word),
        "failed": len(failed_rows),
        "failed_pct": round(len(failed_rows) * 100.0 / max(1, len(by_word)), 2),
        "by_gate": dict(fails.most_common()),
        "examples": {k: v for k, v in examples.items()},
        "rows": failed_rows,
        "compound_published": sum(1 for r in by_word.values() if r["word"] in compounds),
    }
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    print(json.dumps({k: out[k] for k in
                      ("words", "failed", "failed_pct", "by_gate", "examples", "compound_published")},
                     ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
