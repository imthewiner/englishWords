"""DXK-69 续：把 Tier 1（词源构词式与切分全等）候选过一遍发布门，量出真正可发条数。

只读。门口径全部复用 scripts/evidence_gate.py：
  - anchor 门：词根表面锚定 + 词根 etymon 在原文出现
  - 整词祖先门：词根表面以整词形式出现且无连字符 → 挡
  - 连字符词素门：词根以 -x- 形式出现 → 已有证据类型，可直接发

输出 _work/dp_tier1_gate.json。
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
import research  # noqa: E402
import evidence_gate  # noqa: E402
import dp_estimate  # noqa: E402

DB = os.path.join(ROOT, "data", "db", "etymology.db")
MASTER = os.path.join(ROOT, "data", "wordlists", "master.txt")


def compose_parts(txt: str, word: str) -> list[str] | None:
    """复用 dp_estimate 的构词式解析：返回拼起来等于 word 的「A + B …」部件。"""
    for m in dp_estimate.re.finditer(
        r"[A-Za-z\u00c0-\u024f][A-Za-z\u00c0-\u024f\-]*(?:\s*\+\s*-?[A-Za-z\u00c0-\u024f][A-Za-z\u00c0-\u024f\-]*)+",
        txt or "",
    ):
        parts = [dp_estimate.re.sub(r"[^A-Za-z\u00c0-\u024f]", "", s) for s in m.group(0).split("+")]
        if parts and "".join(parts).lower() == word:
            return parts
    return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=DB)
    ap.add_argument("--out", default=os.path.join(ROOT, "_work", "dp_tier1_gate.json"))
    args = ap.parse_args()

    con = sqlite3.connect(args.db)
    con.row_factory = sqlite3.Row
    cat = research.load_catalog(con)
    trie = dp_estimate.build_trie(cat)
    words = {str(r[0]).lower() for r in con.execute("select word from words")}
    etym = {str(r[0]).lower(): r[1] for r in con.execute(
        "select word, etymology_en from research where etymology_en is not null and etymology_en != ''")}
    with open(MASTER, encoding="utf-8") as f:
        master = [l.strip().lower() for l in f if l.strip()]

    tier1 = []
    for w in sorted(set(master) - words):
        pieces, _c = dp_estimate.segment_fast(w, trie)
        if not pieces or not research.pick_root(pieces):
            continue
        if any(not p.get("id") for p in pieces):
            continue
        txt = etym.get(w, "")
        parts = compose_parts(txt, w)
        if not parts:
            continue
        if {p.lower() for p in parts} != {str(p["surface"]).lower() for p in pieces}:
            continue
        tier1.append((w, pieces, txt))

    stats = {
        "tier1_total": len(tier1),
        "anchor_pass": 0,
        "ancestor_blocked": 0,
        "hyphen_evidence": 0,
        "publishable": 0,
        "fail_no_text": 0,
    }
    reason: dict[str, int] = {}
    ok_rows = []
    for w, pieces, txt in tier1:
        root = research.pick_root(pieces)
        a_ok, a_why = evidence_gate.anchor_for_entry(con, root, txt)
        if a_ok:
            stats["anchor_pass"] += 1
        else:
            reason[a_why.split("（")[0]] = reason.get(a_why.split("（")[0], 0) + 1
        anc, anc_why = evidence_gate.ancestor_guard(con, root, txt, pieces)
        if anc:
            stats["ancestor_blocked"] += 1
            reason["整词祖先"] = reason.get("整词祖先", 0) + 1
        hy = evidence_gate.hyphen_morpheme_present(con, root, txt)
        if hy:
            stats["hyphen_evidence"] += 1
        if a_ok and not anc:
            stats["publishable"] += 1
            ok_rows.append({
                "word": w,
                "seg": dp_estimate.seg_str(pieces),
                "root": root,
                "etym_compose": " + ".join(piece for piece in [p.strip("-") for p in compose_parts(txt, w)]),
                "hyphen": hy,
                "etym_first": dp_estimate.first_sentence(txt),
            })
        elif not txt:
            stats["fail_no_text"] += 1

    out = {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "db": os.path.relpath(args.db, ROOT).replace("\\", "/"),
        "words_published": len(words),
        "stats": stats,
        "fail_reason": dict(sorted(reason.items(), key=lambda kv: -kv[1])),
        "sample_pass": ok_rows[:20],
        "all_pass_words": sorted(r["word"] for r in ok_rows),
        "note": (
            "publishable = Tier1（词源「A + B」构词式与切分部件集合全等、零残留、有 root）"
            " 且过 anchor 门且未被整词祖先门挡。"
            "hyphen 为现有证据类型命中数（非新增门）。"
        ),
    }
    with open(args.out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    con.close()
    print(json.dumps({"stats": stats, "fail_reason": out["fail_reason"]}, ensure_ascii=False, indent=1))
    print("\n通过样例：")
    for r in out["sample_pass"][:10]:
        print("  %-20s %-32s %s" % (r["word"], r["seg"], r["etym_compose"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
