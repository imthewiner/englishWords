"""DXK-73 H 阶段 任务1：未收录原因分类报告（只读，不写 words / word_parts / research）。

五类口径（互斥，按优先级从高到低判）：

  no_etymology     master 中未进 words，且没有 etymology_en（无 research 行，或原文为空）
  etymology_junk   有原文，但整段是 Wiktionary 词源树碎片（语言名与 *词形 平铺成串），
                   且其中摘不出可用的构词式（`A + B` 拼接等于该词）
  no_morpheme      原文可用（模板或构词式），但切分所需部件在 entries 里缺失
  structure_fail   切分能完整解析，但结构门不过（细分到具体门项；含「复合型不进词族」政策门）
  dp_only          没有模板/构词式证据，只能靠 DP 匹配（细分 DP 结果与结构门）

判定顺序固定的理由：先问「有没有原文」，再问「原文是不是可用的」，再问「部件够不够」，
最后才问「切分能不能过门」。dp_only 是证据缺口，不是质量失败，单列。

用法：python scripts/uncaptured_report.py [--db ...] [--json-out ...] [--md-out ...]
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import re
import sqlite3
import sys
import time
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import blocked_after_f as B  # noqa: E402
import dp_estimate  # noqa: E402
import gap_unlock  # noqa: E402
import research  # noqa: E402

DB = os.path.join(ROOT, "data", "db", "etymology.db")
REPORT_DIR = os.path.join(ROOT, "data", "reports")
JSON_OUT = os.path.join(REPORT_DIR, "uncaptured.json")
MD_OUT = os.path.join(REPORT_DIR, "uncaptured.md")
CSV_OUT = os.path.join(REPORT_DIR, "uncaptured_words.csv")

# 词源树碎片的判据：开头 140 字内没有句读，却平铺了 ≥3 个语言标签。
# 例：`English conjugal Middle English -ly English -ly English conjugally From conjugal + -ly.`
# 正常词源是成句叙述（`From Middle English ...`），开头即有句读或只有一个语言标签。
LANG_TAGS = re.compile(
    r"\b(?:English|Latin|French|Greek|German|Dutch|Italian|Spanish|Portuguese|"
    r"Old English|Middle English|Old French|Middle French|Old Norse|Sanskrit|Arabic|"
    r"Hebrew|Ancient Greek|Anglo-Norman|Old High German|Modern English|Danish|Swedish|"
    r"Icelandic|Catalan|Romanian|Irish|Welsh|Persian|Turkish|Russian|Polish|Czech|"
    r"Ukrainian|Hungarian|Finnish|Estonian|Afrikaans|Malay|Chinese|Japanese|"
    r"Proto-[A-Z][A-Za-z-]+)\b"
)
PUNCT = re.compile(r"[.,;:!?]")

CATEGORIES = ("no_etymology", "etymology_junk", "no_morpheme", "structure_fail", "dp_only")
CATEGORY_ZH = {
    "no_etymology": "无词源原文",
    "etymology_junk": "原文是词源树碎片",
    "no_morpheme": "库内缺词素",
    "structure_fail": "结构门不过",
    "dp_only": "仅有 DP 切分",
}


def is_tree_fragment(text: str) -> bool:
    head = (text or "")[:140]
    if head.lstrip().lower().startswith("etymology tree"):
        return True
    return not PUNCT.search(head) and len(LANG_TAGS.findall(head)) >= 3


def gate_key(gate: str) -> str:
    """门项归并键：复合型不是失败，保留全名；其余按中文冒号前的门名归并。"""
    if gate.startswith("复合型"):
        return gate
    return gate.split("：")[0]


def add_example(bucket: dict, key: str, word: str, limit: int = 5) -> None:
    ex = bucket.setdefault(key, [])
    if len(ex) < limit:
        ex.append(word)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=DB)
    ap.add_argument("--json-out", default=JSON_OUT)
    ap.add_argument("--md-out", default=MD_OUT)
    ap.add_argument("--csv-out", default=CSV_OUT)
    ap.add_argument("--top", type=int, default=20)
    args = ap.parse_args()

    t0 = time.time()
    con = sqlite3.connect(args.db, timeout=60)
    con.row_factory = sqlite3.Row
    ent = B.Entries(con)
    words = {str(r[0]).lower() for r in con.execute("select word from words")}
    research_rows = {
        str(r[0]).lower(): (r[1] or "")
        for r in con.execute("select word, etymology_en from research")
    }
    catalog = research.load_catalog(con)
    con.close()
    trie = dp_estimate.build_trie(catalog)

    master = B.load_master()
    tpl_affix = B.load_jsonl_parts(B.TPL_AFFIX)
    tpl_compound = B.load_jsonl_parts(B.TPL_COMPOUND)
    compounds = set(tpl_compound)
    _comp_path = os.path.join(ROOT, "_work", "compound_words.json")
    if os.path.exists(_comp_path):
        _cw = json.load(open(_comp_path, encoding="utf-8")).get("words") or {}
        compounds |= {w for w, info in _cw.items() if "en" in (info.get("langs") or [])}
    affix = B.load_affix_index()
    forms_all = set(ent.form_cands)
    _wl = {}
    _wlp = os.path.join(ROOT, "_work", "affix_whitelist.json")
    if os.path.exists(_wlp):
        _wl = json.load(open(_wlp, encoding="utf-8")).get("counts") or {}
    _PURE_AFFIX = set(_wl.get("prefix") or {}) | set(_wl.get("suffix") or {})

    def tpl_params_of(w: str) -> set[str]:
        out: set[str] = set()
        for row in affix.get(w, []):
            out.update(row.get("params") or [])
        return out

    candidates = sorted(master - words)
    cat = collections.Counter()
    sub = collections.defaultdict(collections.Counter)          # 二级原因
    examples = collections.defaultdict(list)
    gate_counts = collections.Counter()                        # structure_fail 细分门项
    gate_detail = collections.Counter()                        # 带细节的门项
    missing_parts = collections.Counter()                      # no_morpheme 缺的部件
    missing_words = collections.defaultdict(set)
    publishable = {"template": [], "compose": []}
    per_word: list[tuple[str, str, str]] = []                  # (word, 一级类别, 二级原因)

    def mark(word: str, category: str, subcat: str = "") -> None:
        per_word.append((word, category, subcat))

    def fail(word: str, gate: str) -> None:
        cat["structure_fail"] += 1
        key = gate_key(gate)
        gate_counts[key] += 1
        gate_detail[gate] += 1
        mark(word, "structure_fail", key)
        add_example(examples, "structure_fail/" + key, word)

    def no_morpheme(word: str, parts: list[str], src: str) -> None:
        cat["no_morpheme"] += 1
        sub["no_morpheme"][src] += 1
        mark(word, "no_morpheme", src)
        k = len(parts)
        sub["no_morpheme_missing"]["1" if k == 1 else "2" if k == 2 else "3+"] += 1
        for p in parts:
            missing_parts[p] += 1
            missing_words[p].add(word)
        add_example(examples, "no_morpheme", word)

    for w in candidates:
        txt = research_rows.get(w, "")
        if w not in research_rows or not txt.strip():
            cat["no_etymology"] += 1
            sub["no_etymology"]["no_research_row" if w not in research_rows else "empty_etymology"] += 1
            mark(w, "no_etymology", "no_research_row" if w not in research_rows else "empty_etymology")
            add_example(examples, "no_etymology", w)
            continue

        tpl = tpl_affix.get(w)
        comp = gap_unlock.compose_parts(txt, w)
        junk = is_tree_fragment(txt)
        compound = w in compounds

        if tpl or comp:
            if tpl:
                if "".join(tpl) != w:
                    fail(w, "模板拼接不全等")
                    continue
                pieces = B.seg_pieces(ent, w, tpl, "template")
                miss = [p["surface"] for p in pieces if not p.get("id")]
                if miss:
                    no_morpheme(w, miss, "template")
                    continue
            else:
                miss = [p for p in comp if p not in forms_all]
                if miss:
                    no_morpheme(w, miss, "compose")
                    continue
                pieces = B.seg_pieces(ent, w, comp, "compose")

            if compound:
                fail(w, "复合型（政策：不进 words）")
                continue
            # 与 publish_text_parts 同口径：≥2 个 master 整词 root（非纯词缀）→ 自由词复合，不进词族
            if sum(1 for p in pieces if p.get("type") == "root"
                   and str(p.get("surface", "")) in master
                   and str(p.get("surface", "")) not in _PURE_AFFIX) >= 2:
                fail(w, "复合型（政策：不进 words）")
                continue
            gate = B.gate_split(ent, w, pieces, txt, tpl_params_of(w), compound, compose_evidence=not tpl)
            if gate is None:
                publishable["template" if tpl else "compose"].append(w)
                mark(w, "publishable", "template" if tpl else "compose")
            else:
                fail(w, gate)
            continue

        if junk:
            cat["etymology_junk"] += 1
            dp_pieces, _cov = dp_estimate.segment_fast(w, trie)
            junk_sub = "dp_all_parts" if dp_pieces and all(p.get("id") for p in dp_pieces) else "dp_no_usable_split"
            sub["etymology_junk"][junk_sub] += 1
            mark(w, "etymology_junk", junk_sub)
            add_example(examples, "etymology_junk", w)
            continue

        # 无模板、无构词式 → 只有 DP
        cat["dp_only"] += 1
        dp_pieces, _cov = dp_estimate.segment_fast(w, trie)
        zero = bool(dp_pieces) and all(p.get("id") for p in dp_pieces)
        root = research.pick_root(dp_pieces) if zero else None
        if compound:
            sub["dp_only"]["compound_policy"] += 1
            mark(w, "dp_only", "compound_policy")
            add_example(examples, "dp_only/compound", w)
        elif not dp_pieces:
            sub["dp_only"]["dp_no_split"] += 1
            mark(w, "dp_only", "dp_no_split")
            add_example(examples, "dp_only/dp_no_split", w)
        elif not zero:
            sub["dp_only"]["dp_residue"] += 1
            mark(w, "dp_only", "dp_residue")
            add_example(examples, "dp_only/dp_residue", w)
        elif not root:
            sub["dp_only"]["dp_zero_no_root"] += 1
            mark(w, "dp_only", "dp_zero_no_root")
            add_example(examples, "dp_only/dp_zero_no_root", w)
        else:
            pieces = [{"surface": p["surface"], "id": p["id"], "type": p["type"]} for p in dp_pieces]
            gate = B.gate_split(ent, w, pieces, txt, tpl_params_of(w), False)
            if gate is None:
                sub["dp_only"]["dp_zero_struct_pass"] += 1
                mark(w, "dp_only", "dp_zero_struct_pass")
                add_example(examples, "dp_only/dp_zero_struct_pass", w)
            else:
                sub["dp_only"]["dp_zero_struct_fail"] += 1
                mark(w, "dp_only", "dp_zero_struct_fail_" + gate_key(gate))
                add_example(examples, "dp_only/dp_zero_struct_fail_" + gate_key(gate), w)

    documented = sum(cat[k] for k in CATEGORIES)
    leftover = len(candidates) - documented - len(publishable["template"]) - len(publishable["compose"])

    out = {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "db": os.path.relpath(args.db, ROOT).replace("\\", "/"),
        "master_total": len(master),
        "words_published": len(words),
        "candidates": len(candidates),
        "categories": {k: cat[k] for k in CATEGORIES},
        "coverage_pct": round(len(words) * 100.0 / len(master), 2),
        "sub": {k: dict(v.most_common()) for k, v in sub.items()},
        "structure_fail_gates": dict(gate_counts.most_common()),
        "structure_fail_gate_detail": dict(gate_detail.most_common(20)),
        "no_morpheme_missing_top": [
            {
                "part": p,
                "words": len(missing_words[p]),
                "occurrences": n,
                "examples": sorted(missing_words[p])[:4],
            }
            for p, n in missing_parts.most_common(args.top)
        ],
        "publishable_not_published": {
            "template": publishable["template"][:20],
            "compose": publishable["compose"][:20],
            "template_count": len(publishable["template"]),
            "compose_count": len(publishable["compose"]),
        },
        "examples": {k: list(v) for k, v in examples.items()},
        "accounting": {
            "five_categories": documented,
            "publishable_not_published": len(publishable["template"]) + len(publishable["compose"]),
            "unaccounted": leftover,
        },
        "elapsed_sec": round(time.time() - t0, 1),
    }
    assert leftover == 0, f"分类未覆盖全部候选：剩 {leftover}"

    os.makedirs(os.path.dirname(args.json_out), exist_ok=True)
    with open(args.json_out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    write_md(out, args.md_out)
    with open(args.csv_out, "w", encoding="utf-8-sig", newline="") as f:
        f.write("word,category,subcategory\n")
        for word, category, subcat in sorted(per_word):
            f.write("%s,%s,%s\n" % (word, category, subcat))
    print(json.dumps({k: out[k] for k in ("master_total", "words_published", "candidates",
                                          "categories", "coverage_pct", "accounting", "elapsed_sec")},
                     ensure_ascii=False, indent=1))
    return 0


def write_md(out: dict, path: str) -> None:
    total = out["candidates"]
    cats = out["categories"]
    pct = lambda n: f"{n * 100.0 / total:.1f}%"

    lines = [
        "# 未收录单词原因分类报告",
        "",
        f"生成时间：{out['generated_at']}　数据库：`{out['db']}`",
        "",
        "## 一句话结论",
        "",
        f"`master.txt` 共 **{out['master_total']:,}** 词，已进入 `words` **{out['words_published']:,}** 词"
        f"（覆盖率 **{out['coverage_pct']}%**），剩余 **{total:,}** 词未收录。"
        f"这 {total / 10000:.1f} 万词里 **大部分不是词根词缀结构**，硬切就是造假；能靠证据发布的量已到顶，"
        "约七成词只适合作为词源探源展示，不进词族。",
        "",
        f"**先纠正一个口径**：父任务的进度说明写「68,251 词已全部处理完毕」，实际不成立。"
        f"有 **{out['sub'].get('no_etymology', {}).get('no_research_row', 0):,}** 个词在 `research` 表里"
        "没有记录（从未抓过），另有 "
        f"**{out['sub'].get('no_etymology', {}).get('empty_etymology', 0):,}** 个词有记录但原文为空。"
        "这部分不是「没通过门」，而是「没探过源」，要补只能重跑抓取。",
        "",
        "## 分类汇总",
        "",
        "| 类别 | 含义 | 词数 | 占未收录 |",
        "| --- | --- | ---: | ---: |",
    ]
    for k in CATEGORIES:
        lines.append(f"| `{k}` | {CATEGORY_ZH[k]} | {cats[k]:,} | {pct(cats[k])} |")
    pub_cnt = out["publishable_not_published"]["template_count"] + out["publishable_not_published"]["compose_count"]
    lines += [
        f"| （可发未发） | 证据与结构门全过、只是没写进 `words` | {pub_cnt:,} | {pct(pub_cnt)} |",
        f"| **合计** |  | **{sum(cats.values()) + pub_cnt:,}** | **100.0%** |",
        "",
        f"合计等于未收录总数 {total:,}，无遗漏。",
        "",
        "判定顺序固定为：无原文 → 原文不可用（树碎片）→ 缺部件 → 结构门不过 → 仅 DP。"
        "每词只归一类，取最先命中的原因。**与 DXK-72 的 cat1–cat4 不可直接相减**："
        "那批按证据路径分桶，本报告先把「树碎片」和「从未抓取」单拎出来，所以 `dp_only` 比当时的 36,967 少。",
        "",
        "## 1. no_etymology：无词源原文",
        "",
        f"共 **{cats['no_etymology']:,}** 词。",
        "",
    ]
    ns = out["sub"].get("no_etymology", {})
    lines += [
        "| 细分 | 词数 |",
        "| --- | ---: |",
        f"| `research` 表里没有该词的行 | {ns.get('no_research_row', 0):,} |",
        f"| 有 `research` 行但 `etymology_en` 为空 | {ns.get('empty_etymology', 0):,} |",
        "",
        "无原文即无依据，按项目铁律不补写、不硬拆。",
        "",
        "## 2. etymology_junk：原文是词源树碎片",
        "",
        f"共 **{cats['etymology_junk']:,}** 词。判据：开头 140 字内无句读，却平铺 ≥3 个语言标签"
        "（`English … Middle English … Latin … From X + -y.`）。这类是 Wiktionary 词源树被拍平成字符串，"
        "不是可读叙述，且摘不出拼接等于单词的构词式。",
        "",
    ]
    js = out["sub"].get("etymology_junk", {})
    lines += [
        "| 细分 | 词数 |",
        "| --- | ---: |",
        f"| 碎片中 DP 能全匹配（无构词式证据，仍不可发） | {js.get('dp_all_parts', 0):,} |",
        f"| 碎片中 DP 也切不出 | {js.get('dp_no_usable_split', 0):,} |",
        "",
        "## 3. no_morpheme：库内缺词素",
        "",
        f"共 **{cats['no_morpheme']:,}** 词。原文给出了可用的模板或构词式，但切分所需部件在 `entries` 里没有建档。"
        "这是唯一还能靠「补词素」继续扩量的类别，但边际收益已经很低（G 阶段补 502 个部件只换来 1,339 词）。",
        "",
    ]
    nm = out["sub"].get("no_morpheme", {})
    lines += [
        "| 细分 | 词数 |",
        "| --- | ---: |",
        f"| 模板路径缺部件 | {nm.get('template', 0):,} |",
        f"| 构词式路径缺部件 | {nm.get('compose', 0):,} |",
        "",
        "缺几个部件：",
        "",
        "| 缺件数 | 词数 |",
        "| --- | ---: |",
    ]
    for k in ("1", "2", "3+"):
        lines.append(f"| {k} | {out['sub'].get('no_morpheme_missing', {}).get(k, 0):,} |")
    lines += ["", f"缺得最多的部件（top {len(out['no_morpheme_missing_top'])}）：", "",
              "| 部件 | 涉及词数 | 示例 |", "| --- | ---: | --- |"]
    for row in out["no_morpheme_missing_top"]:
        lines.append(f"| `{row['part']}` | {row['words']:,} | {', '.join('`'+e+'`' for e in row['examples'])} |")
    lines += [
        "",
        "## 4. structure_fail：结构门不过",
        "",
        f"共 **{cats['structure_fail']:,}** 词。切分能完整解析（部件齐全、拼接全等），但被某道门挡下。",
        "",
        "| 门项 | 词数 |",
        "| --- | ---: |",
    ]
    for k, v in out["structure_fail_gates"].items():
        lines.append(f"| {k} | {v:,} |")
    lines += [
        "",
        "说明：`复合型（政策：不进 words）` 不是质量失败，是项目定位——"
        "`rail + way`、`wood + …` 这类自由词复合只留探源展示，不进词族。",
        "",
        "带细节的门项（top 20）：",
        "",
    ]
    for k, v in out["structure_fail_gate_detail"].items():
        lines.append(f"- `{k}`：{v:,}")
    lines += [
        "",
        "## 5. dp_only：仅有 DP 切分",
        "",
        f"共 **{cats['dp_only']:,}** 词。没有模板证据，也没有原文构词式，只能靠 DP 匹配猜切分。",
        "",
        "| 细分 | 词数 | 含义 |",
        "| --- | ---: | --- |",
    ]
    ds = out["sub"].get("dp_only", {})
    labels = {
        "compound_policy": "复合型，按政策不进词族",
        "dp_no_split": "DP 也切不出",
        "dp_residue": "DP 有未匹配残留段",
        "dp_zero_no_root": "DP 零残留但无 root",
        "dp_zero_struct_pass": "DP 零残留、部件全在库、结构门全过（唯一缺口是证据）",
        "dp_zero_struct_fail": "DP 零残留但被其它结构门挡",
    }
    for k, label in labels.items():
        lines.append(f"| `{k}` | {ds.get(k, 0):,} | {label} |")
    lines += [
        "",
        "`dp_zero_struct_pass` 这批就是 DXK-72 抽样的「零残留池」：40 条跨字母抽检**错切 25%**，"
        "所以整批不放开。它不是「差一点就能发」，而是「再往下只能猜」。",
        "",
        "## 附：各类典型词",
        "",
    ]
    for key, items in out["examples"].items():
        if items:
            lines.append(f"- `{key}`：{', '.join('`' + e + '`' for e in items)}")
    lines += [
        "",
        "## 附：可发但未发",
        "",
        f"模板路径 {out['publishable_not_published']['template_count']:,} 条、"
        f"构词式路径 {out['publishable_not_published']['compose_count']:,} 条"
        "在本轮判定中结构门全过但未在 `words` 里。这是发布流程的收尾缺口，不是词源问题。",
        "",
        "## 口径与复跑",
        "",
        "- 词表：`data/wordlists/master.txt`（WordNet 3.0，68,251 词）",
        "- 证据源：`_work/tpl_affix.jsonl`（词缀型模板）、`_work/tpl_compound.jsonl`（复合型模板）、"
        "`research.etymology_en` 原文构词式（`A + B` 拼接全等）",
        "- 结构门：与 `scripts/publish_templates.py` / `scripts/publish_etym_compose.py` / "
        "`scripts/evidence_gate.py` 同序（拼接全等 → 部件建档 → ≥1 root → 位置合法 → 残留 → 锚定 → 整词祖先 → 复合政策）",
        "- 复跑：`python scripts/uncaptured_report.py`，输出 `data/reports/uncaptured.json` 与本文件",
        "",
    ]
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines))


if __name__ == "__main__":
    raise SystemExit(main())
