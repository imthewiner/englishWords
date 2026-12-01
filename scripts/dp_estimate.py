"""DXK-69 D 阶段：评估 DP-only 扩量可行性（只度量，不写 words）。

对「master 中尚未进 words」的词跑 DP 切分，统计：
  1) 总可切分数
  2) 零残留数
  3) 部件全部在 entries 的数
  4) 零残留 + 部件全在库 + ≥1 root（候选上限）
并对候选上限分层抽 40 条（跨字母段）附部件类型与词源原文首句。

边界：只读。不改 words / word_parts / research.status。

用法：
  python scripts/dp_estimate.py [--sample 40] [--out _work/dp_estimate.json] [--verify 2000]
"""
from __future__ import annotations

import argparse
import json
import os
import random
import re
import sqlite3
import sys
import time
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import research  # noqa: E402

DB = os.path.join(ROOT, "data", "db", "etymology.db")
MASTER = os.path.join(ROOT, "data", "wordlists", "master.txt")


# ---------- 快速 DP（与 research.segment 同语义，用 trie 代替全表扫描） ----------
def build_trie(catalog: list[tuple[str, str, str]]) -> dict:
    root: dict = {}
    for form, mid, typ in catalog:
        node = root
        for ch in form:
            node = node.setdefault(ch, {})
        node.setdefault("*", []).append((form, mid, typ))
    return root


def segment_fast(word: str, trie: dict) -> tuple[list[dict], float]:
    """复刻 research.segment：最小未覆盖 / 覆盖最多 / 片段最少。"""
    low = word.lower()
    n = len(low)
    best: list[tuple[int, int, int, list[dict]] | None] = [None] * (n + 1)
    best[0] = (0, 0, 0, [])
    for i in range(n):
        cur = best[i]
        if cur is None:
            continue
        uncovered, neg_matched, neg_parts, pieces = cur
        # 1) 单字母未匹配
        cand = (uncovered + 1, neg_matched, neg_parts - 1,
                pieces + [{"surface": low[i], "id": None, "type": "link"}])
        nxt = best[i + 1]
        if nxt is None or cand[:3] < nxt[:3]:
            best[i + 1] = cand
        # 2) 词素匹配（trie 走位，等效于遍历 catalog 找 startswith）
        node = trie
        j = i
        while j < n:
            node = node.get(low[j])
            if node is None:
                break
            j += 1
            for form, mid, typ in node.get("*", ()):
                if typ == "prefix" and i != 0:
                    continue
                if typ == "suffix" and j != n:
                    continue
                if typ == "root" and len(form) < 3:
                    continue
                if i == 0 and j == n and form == low:
                    continue  # 禁自匹配
                cand = (uncovered, neg_matched - len(form), neg_parts - 1,
                        pieces + [{"surface": word[i:j], "id": mid, "type": typ}])
                nxt = best[j]
                if nxt is None or cand[:3] < nxt[:3]:
                    best[j] = cand
    if best[n] is None:
        return [], 0.0
    uncovered, neg_matched, _neg_parts, raw = best[n]
    merged: list[dict] = []
    for p in raw:
        if p["id"] is None and merged and merged[-1]["id"] is None:
            merged[-1]["surface"] += p["surface"]
        else:
            merged.append(p)
    if len(merged) == 1 and merged[0].get("id") and str(merged[0]["surface"]).lower() == low:
        return [], 0.0
    return merged, (-neg_matched) / max(n, 1)


def seg_str(pieces: list[dict]) -> str:
    return "|".join(str(p.get("surface", "")) for p in pieces)


def first_sentence(text: str, limit: int = 240) -> str:
    t = (text or "").strip().replace("\n", " ")
    if not t:
        return ""
    for sep in (". ", "。", "; "):
        idx = t.find(sep)
        if 0 < idx < limit:
            return t[: idx + len(sep)].strip()
    return t[:limit]


def load_meta(con: sqlite3.Connection) -> dict[str, dict]:
    """form -> 条目元信息（类型集合、df），用于抽样标注。"""
    meta: dict[str, dict] = {}
    for row in con.execute("select id,type,form,extra_json from entries"):
        form = str(row["form"]).strip().strip("-").lower()
        try:
            extra = json.loads(row["extra_json"] or "{}")
        except Exception:
            extra = {}
        m = meta.setdefault(form, {"types": set(), "ids": [], "df": extra.get("df")})
        m["types"].add(row["type"])
        m["ids"].append(row["id"])
        if m["df"] is None:
            m["df"] = extra.get("df")
    return meta


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sample", type=int, default=40)
    ap.add_argument("--buckets", type=int, default=8)
    ap.add_argument("--verify", type=int, default=2000, help="与 research.segment 的一致性校验抽样数")
    ap.add_argument("--seed", type=int, default=20261201)
    ap.add_argument("--db", default=DB)
    ap.add_argument("--out", default=os.path.join(ROOT, "_work", "dp_estimate.json"))
    args = ap.parse_args()

    t0 = time.time()
    con = sqlite3.connect(args.db)
    con.row_factory = sqlite3.Row
    cat = research.load_catalog(con)
    trie = build_trie(cat)
    meta = load_meta(con)
    words = {str(r[0]).lower() for r in con.execute("select word from words")}
    with open(MASTER, encoding="utf-8") as f:
        master = [l.strip().lower() for l in f if l.strip()]
    etym = {str(r[0]).lower(): r[1] for r in con.execute(
        "select word, etymology_en from research where etymology_en is not null and etymology_en != ''")}
    con.close()

    candidates = sorted(set(master) - words)

    # 0) 一致性校验：快速 DP 必须与 research.segment 完全一致
    rng = random.Random(args.seed)
    check = rng.sample(candidates, min(args.verify, len(candidates)))
    mismatch = 0
    mismatch_examples = []
    for w in check:
        a, _c = research.segment(w, cat)
        b, _c2 = segment_fast(w, trie)
        if seg_str(a) != seg_str(b):
            mismatch += 1
            if len(mismatch_examples) < 5:
                mismatch_examples.append({"word": w, "slow": seg_str(a), "fast": seg_str(b)})

    # 1) 全量统计
    stats = {
        "candidates": len(candidates),
        "segmentable": 0,          # 能切出 ≥1 个库内词素
        "zero_residue": 0,         # 无任何未匹配字母段
        "all_parts_in_entries": 0,  # 全部部件都有 entries id
        "has_root": 0,
        "candidate_upper": 0,      # 零残留 + 部件全在库 + ≥1 root
        "residue_gate_pass": 0,    # 现行残留门（research.residue_ok）通过数，仅参考
        "upper_with_etym": 0,      # 候选上限里有词源原文的
        "upper_etym_plus": 0,      # 词源原文出现「+」（明写构词式）
        "upper_etym_part_hit": 0,  # 词源原文出现 ≥1 个部件词形（机器可核的构词支持）
        "upper_etym_plus_and_hit": 0,
        "upper_etym_root_hit": 0,  # 词源原文出现 ≥1 个 root 型部件词形（更强的机器门）
        "upper_plus_and_root_hit": 0,
        "upper_etym_compose_match": 0,  # 词源原文里存在「A + B …」且拼起来正好等于该词
        "upper_etym_parts_equal": 0,  # 上述构词式的部件集合与 DP 切分部件集合完全一致
        "upper_no_etym": 0,
    }
    upper_rows: list[dict] = []
    residue_gate_pass_rows: list[dict] = []
    no_root_rows: list[dict] = []
    for w in candidates:
        pieces, _cov = segment_fast(w, trie)
        if not pieces:
            continue
        morphemes = [p for p in pieces if p.get("id")]
        if not morphemes:
            continue
        stats["segmentable"] += 1
        zero = all(p.get("id") for p in pieces)
        all_in = all(p.get("id") for p in morphemes) and len(morphemes) == len(pieces)
        root = research.pick_root(pieces)
        if zero:
            stats["zero_residue"] += 1
        if all_in:
            stats["all_parts_in_entries"] += 1
        if root:
            stats["has_root"] += 1
        else:
            if len(no_root_rows) < 200:
                no_root_rows.append({"word": w, "seg": seg_str(pieces)})
        ok_res, _why = research.residue_ok(pieces, w)
        if ok_res:
            stats["residue_gate_pass"] += 1
        if zero and all_in and root:
            stats["candidate_upper"] += 1
            txt = etym.get(w, "")
            low_txt = txt.lower()
            hits = [p["surface"].lower() for p in pieces
                    if len(p["surface"]) >= 3
                    and re.search(r"\b%s\b" % re.escape(p["surface"].lower()), low_txt)]
            root_hits = [p["surface"].lower() for p in pieces
                         if p.get("type") == "root" and len(p["surface"]) >= 3
                         and re.search(r"\b%s\b" % re.escape(p["surface"].lower()), low_txt)]
            plus = low_txt.count("+") + low_txt.count("＋")
            compose = False
            compose_parts: list[str] = []
            for m in re.finditer(r"[A-Za-z\u00c0-\u024f][A-Za-z\u00c0-\u024f\-]*(?:\s*\+\s*-?[A-Za-z\u00c0-\u024f][A-Za-z\u00c0-\u024f\-]*)+", txt):
                pieces_txt = [re.sub(r"[^A-Za-z\u00c0-\u024f]", "", s) for s in m.group(0).split("+")]
                if pieces_txt and "".join(pieces_txt).lower() == w:
                    compose = True
                    compose_parts = pieces_txt
                    break
            dp_surfaces = {str(p["surface"]).lower() for p in pieces}
            compose_equal = bool(compose) and {s.lower() for s in compose_parts} == dp_surfaces
            if txt:
                stats["upper_with_etym"] += 1
            else:
                stats["upper_no_etym"] += 1
            if plus:
                stats["upper_etym_plus"] += 1
            if hits:
                stats["upper_etym_part_hit"] += 1
            if plus and hits:
                stats["upper_etym_plus_and_hit"] += 1
            if root_hits:
                stats["upper_etym_root_hit"] += 1
                if plus:
                    stats["upper_plus_and_root_hit"] += 1
            if compose:
                stats["upper_etym_compose_match"] += 1
            if compose_equal:
                stats["upper_etym_parts_equal"] += 1
            upper_rows.append({
                "word": w,
                "seg": seg_str(pieces),
                "parts": [{"surface": p["surface"], "type": p["type"], "id": p["id"]} for p in pieces],
                "n_parts": len(pieces),
                "has_etym": w in etym,
                "etym_plus": plus,
                "etym_part_hits": hits,
                "etym_root_hits": root_hits,
                "etym_compose_match": compose,
                "etym_parts_equal": compose_equal,
            })
            residue_gate_pass_rows.append(w)

    stats["elapsed_sec"] = round(time.time() - t0, 1)

    # 2) 分层抽样：按首字母切 8 段，每段等距取
    upper_rows.sort(key=lambda r: r["word"])
    by_letter: dict[str, list[dict]] = {}
    for r in upper_rows:
        by_letter.setdefault(r["word"][0], []).append(r)
    letters = sorted(by_letter)
    per = max(1, args.sample // args.buckets)
    edge = [round(i * len(letters) / args.buckets) for i in range(args.buckets + 1)]
    sample: list[dict] = []
    for b in range(args.buckets):
        bucket = letters[edge[b]: edge[b + 1]]
        pool = [r for L in bucket for r in by_letter[L]]
        if not pool:
            continue
        take = min(per, len(pool))
        step = len(pool) / take
        for k in range(take):
            if len(sample) >= args.sample:
                break
            sample.append(pool[min(int(k * step), len(pool) - 1)])
    # 补足到 sample 条（分桶取整可能少 1-2 条）
    if len(sample) < args.sample:
        used = {r["word"] for r in sample}
        for r in upper_rows:
            if len(sample) >= args.sample:
                break
            if r["word"] not in used:
                sample.append(r)
                used.add(r["word"])

    master_set = set(master)
    for r in sample:
        r["part_detail"] = []
        for p in r["parts"]:
            form = str(p["surface"]).lower()
            m = meta.get(form, {})
            r["part_detail"].append({
                "surface": p["surface"],
                "id": p["id"],
                "type": p["type"],
                "types_in_entries": sorted(m.get("types", [])),
                "df": m.get("df"),
                "is_master_word": form in master_set,
            })
        r["etym_first"] = first_sentence(etym.get(r["word"], ""))

    out = {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "db": os.path.relpath(args.db, ROOT).replace("\\", "/"),
        "master_total": len(set(master)),
        "words_published": len(words),
        "catalog_forms": len(cat),
        "dp_consistency": {
            "checked": len(check),
            "mismatch": mismatch,
            "examples": mismatch_examples,
        },
        "counts": stats,
        "note_on_conditions": (
            "DP 匹配出的部件必然带 entries id（catalog 只来自 entries），"
            "故「部件全在 entries」与「零残留」在度量上等价；"
            "真正独立的过滤项只有「≥1 root」。"
        ),
        "no_root_examples": no_root_rows[:20],
        "sample": sample,
        "assessment": {},
    }
    with open(args.out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)

    print(json.dumps({k: out[k] for k in ("master_total", "words_published", "catalog_forms",
                                          "dp_consistency", "counts")}, ensure_ascii=False, indent=1))
    print("\n抽样 %d 条：" % len(sample))
    for r in sample:
        print("  %-22s %-42s %s" % (r["word"], r["seg"], (r["etym_first"] or "(无词源原文)")[:70]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
