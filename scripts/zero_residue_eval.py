"""DXK-72 G 阶段 任务3：评估「零残留」DP-only 子集（只度量，不发布）。

口径：
  候选 = master - words，且**没有模板、没有词源构词式**（纯 DP 才可切）
  入选 = DP 零残留（无未匹配字母段）+ 部件全在 entries + >=1 root
  另报：这些入选词还被哪些门挡（锚定门 / 整词祖先门 / 复合型政策）

抽 40 条跨字母段，输出词 / 切分 / 部件（类型、是否 WordNet 整词、df）/ 词源首句 / 门，
供人工判断错切类型。

用法：
  python scripts/zero_residue_eval.py [--sample 40] [--out _work/zero_residue_eval.json]
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import sqlite3
import sys
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import blocked_after_f as B  # noqa: E402
import research  # noqa: E402
import dp_estimate  # noqa: E402
import gap_unlock  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=B.DB)
    ap.add_argument("--sample", type=int, default=40)
    ap.add_argument("--buckets", type=int, default=8)
    ap.add_argument("--out", default=os.path.join(ROOT, "_work", "zero_residue_eval.json"))
    args = ap.parse_args()

    con = sqlite3.connect(args.db, timeout=60)
    con.row_factory = sqlite3.Row
    ent = B.Entries(con)
    words = {str(r[0]).lower() for r in con.execute("select word from words")}
    etym = {str(r[0]).lower(): (r[1] or "") for r in con.execute(
        "select word, etymology_en from research where etymology_en is not null and etymology_en != ''")}
    catalog = research.load_catalog(con)
    df = {}
    for r in con.execute("select id, coalesce(extra_json,'') e from entries"):
        try:
            d = json.loads(r["e"] or "{}")
        except Exception:
            d = {}
        df[r["id"]] = d.get("df")
    con.close()
    trie = dp_estimate.build_trie(catalog)

    master = B.load_master()
    tpl = B.load_jsonl_parts(B.TPL_AFFIX)
    compounds = B.load_compounds()
    affix = B.load_affix_index()
    forms_all = set(ent.form_cands)

    def tpl_params_of(w: str) -> set[str]:
        out: set[str] = set()
        for row in affix.get(w, []):
            out.update(row.get("params") or [])
        return out

    rows: list[dict] = []
    gate_pass_rows: list[dict] = []
    gates_c: collections.Counter = collections.Counter()
    for w in sorted(master - words):
        if w in tpl:
            continue
        comp = gap_unlock.compose_parts(etym.get(w, ""), w)
        if comp:
            continue
        pieces, _c = dp_estimate.segment_fast(w, trie)
        if not pieces or not all(p.get("id") for p in pieces):
            continue
        if not research.pick_root(pieces):
            continue
        txt = etym.get(w, "")
        g = B.gate_split(ent, w, pieces, txt, tpl_params_of(w), w in compounds)
        gates_c[g.split("：")[0] if g else "全过"] += 1
        rows.append({
            "word": w,
            "seg": dp_estimate.seg_str(pieces),
            "parts": [{"surface": p["surface"], "type": p["type"], "id": p["id"],
                       "is_master_word": str(p["surface"]).lower() in master,
                       "df": df.get(p["id"])} for p in pieces],
            "n_parts": len(pieces),
            "gate": g or "全过",
            "etym_first": dp_estimate.first_sentence(txt),
            "_etym_full": txt,
        })
        if g is None:
            gate_pass_rows.append(rows[-1])

    # 复核「全过」桶：用 evidence_gate 原函数逐条确认（本地批量实现可能与其口径有微差）
    import evidence_gate  # noqa: E402
    con2 = sqlite3.connect(args.db, timeout=60)
    con2.row_factory = sqlite3.Row
    gate_pass_rows = []
    recheck_moved = 0
    for r in rows:
        if r["gate"] != "全过":
            continue
        pieces = [{"surface": p["surface"], "id": p["id"], "type": p["type"]} for p in r["parts"]]
        root = research.pick_root(pieces)
        a_ok, a_why = evidence_gate.anchor_for_entry(con2, root, r["_etym_full"])
        anc = False
        if a_ok:
            anc, _ = evidence_gate.ancestor_guard(con2, root, r["_etym_full"], pieces)
        if not a_ok:
            r["gate"] = "锚定门（evidence_gate 复核）"
            recheck_moved += 1
        elif anc:
            root_forms = ent.id_forms.get(root, set())
            if B.forms_hyphen(root_forms, r["_etym_full"]) or (root_forms & tpl_params_of(r["word"])):
                gate_pass_rows.append(r)   # F 阶段放宽：连字符形式/kaikki 模板参数 → 构词成分
            else:
                r["gate"] = "整词祖先门（evidence_gate 复核）"
                recheck_moved += 1
        else:
            gate_pass_rows.append(r)
    con2.close()
    gates_c = collections.Counter(r["gate"].split("：")[0] for r in rows)
    gates_c["全过"] = len(gate_pass_rows)
    gates_c["锚定门"] = gates_c.get("锚定门", 0) + gates_c.pop("锚定门（evidence_gate 复核）", 0)
    gates_c["整词祖先门"] = gates_c.get("整词祖先门", 0) + gates_c.pop("整词祖先门（evidence_gate 复核）", 0)

    by_letter: dict[str, list[dict]] = collections.defaultdict(list)
    for r in rows:
        by_letter[r["word"][0]].append(r)
    letters = sorted(by_letter)
    per = max(1, args.sample // args.buckets)
    edge = [round(i * len(letters) / args.buckets) for i in range(args.buckets + 1)]
    sample: list[dict] = []
    for b in range(args.buckets):
        pool = [r for L in letters[edge[b]: edge[b + 1]] for r in by_letter[L]]
        if not pool:
            continue
        take = min(per, len(pool))
        step = len(pool) / take
        for k in range(take):
            if len(sample) >= args.sample:
                break
            sample.append(pool[min(int(k * step), len(pool) - 1)])
    if len(sample) < args.sample:
        used = {r["word"] for r in sample}
        for r in rows:
            if len(sample) >= args.sample:
                break
            if r["word"] not in used:
                sample.append(r)
                used.add(r["word"])

    out = {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "db": os.path.relpath(args.db, ROOT).replace("\\", "/"),
        "words_published": len(words),
        "candidates": len(set(master) - words),
        "no_evidence": len(set(master) - words) - len(tpl.keys() & (set(master) - words)),
        "zero_residue_pool": len(rows),
        "gates": dict(gates_c.most_common()),
        "gate_pass": len(gate_pass_rows),
        "sample": sample,
        "sample_gate_pass": (sorted(gate_pass_rows, key=lambda r: r["word"])[::max(1, len(gate_pass_rows) // 12)][:12]
                             if gate_pass_rows else []),
    }
    with open(args.out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)

    print(json.dumps({k: out[k] for k in ("words_published", "zero_residue_pool", "gates")},
                     ensure_ascii=False, indent=1))
    print("\nsample %d" % len(sample))
    for r in sample:
        print("%-22s %-44s %s" % (r["word"], r["seg"], r["gate"]))
        print("    %s" % (r["etym_first"] or "(无词源原文)")[:150])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
