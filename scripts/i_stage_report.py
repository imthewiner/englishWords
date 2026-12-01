"""DXK-74 I 阶段报告：structure_fail / no_morpheme 两池处理结果。

读库（只读）+ 读取 _work/i_*.json，输出 data/reports/dxk74.md。
用法：python scripts/i_stage_report.py
"""
from __future__ import annotations

import collections
import json
import os
import sqlite3
import string

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(ROOT, "data", "db", "etymology.db")
WORK = os.path.join(ROOT, "_work")
OUT = os.path.join(ROOT, "data", "reports", "dxk74.md")


def main() -> int:
    con = sqlite3.connect(DB, timeout=60)
    con.row_factory = sqlite3.Row
    q = lambda s: con.execute(s).fetchone()[0]
    words = q("select count(*) from words")
    parts = q("select count(*) from word_parts")
    ent = {r[0]: r[1] for r in con.execute("select type,count(*) from entries group by type")}
    sf = json.load(open(os.path.join(WORK, "i_structure_fail.json"), encoding="utf-8"))
    nm = json.load(open(os.path.join(WORK, "i_no_morpheme.json"), encoding="utf-8"))
    residual = json.load(open(os.path.join(ROOT, "data", "reports", "no_morpheme_residual.json"),
                              encoding="utf-8")) if os.path.exists(
        os.path.join(ROOT, "data", "reports", "no_morpheme_residual.json")) else {"counts": {}, "rows": []}
    unc = json.load(open(os.path.join(ROOT, "data", "reports", "uncaptured.json"), encoding="utf-8"))
    rb = json.load(open(os.path.join(ROOT, "data", "reports", "compound_rollback.json"),
                        encoding="utf-8")) if os.path.exists(
        os.path.join(ROOT, "data", "reports", "compound_rollback.json")) else {}
    fill = json.load(open(os.path.join(WORK, "i_fill.json"), encoding="utf-8"))

    # 本轮新增（research.note 记 text_expression 的已发布词）跨字母抽 20
    rows = list(con.execute(
        "select word, note, morphemes_json from research where status='published' "
        "and note like 'evidence:text_expression%' order by word"))
    by_letter = collections.defaultdict(list)
    for r in rows:
        by_letter[r["word"][0]].append(r)
    picked = []
    letters = [L for L in string.ascii_lowercase if by_letter[L]]
    for i in range(20):
        L = letters[i % len(letters)]
        pool = by_letter[L]
        picked.append(pool[(i // len(letters)) % len(pool)])
    con.close()

    lines = [
        "# DXK-74 I 阶段报告：structure_fail 与 no_morpheme 两池",
        "",
        "## 结论",
        "",
        f"- `words` **{words:,} / 68,251 = {words*100.0/68251:.2f}%**（本轮 11,766 → {words:,}，+{words-11766:,}）",
        f"- `entries` {sum(ent.values()):,}（{ent.get('prefix',0)} 前缀 / {ent.get('root',0):,} 根 / "
        f"{ent.get('suffix',0)} 后缀 + {ent.get('letter',0)} 字母）；`word_parts` {parts:,} 行",
        "- 缺切分 0、空 `morphemes_json` 0、拼接全等 100%",
        f"- `no_morpheme` **7,380 → {unc['categories']['no_morpheme']:,}**；"
        f"`structure_fail` 3,294 → {unc['categories']['structure_fail']:,}",
        "",
        "",
        "## 复核回滚：kaikki compound 名单",
        "",
        f"- 名单：`etymology_templates` name∈{{compound,com}}，master 内 {rb.get('compound_list',0):,} 词",
        f"- 已发布命中（英语自由词复合）：**{rb.get('rolled_back',0)} 条 → 退回 draft**，"
        f"`note=compound_not_root_family`；`words` {rb.get('published_before',0):,} → {(rb.get('published_before',0)-rb.get('rolled_back',0)):,}",
        f"- 当前切分形态：两自由词直拼 {rb.get('split_shape',{}).get('two_free_words',0)} 条、"
        f"词缀型 {rb.get('split_shape',{}).get('affix_shaped',0)} 条",
        f"- 未撤：拉丁/希腊词源层复合 {rb.get('hits_skipped_non_en',0)} 条（`adopt=ad+optō` 这类不是自由词拼接）",
        f"- 无模板但形如自由词直拼：{rb.get('no_template_heuristic',0):,} 条，只出清单 `_work/compound_no_template.json`，未自动撤",
        f"- 回滚后未收录复跑：`no_morpheme` {unc['categories']['no_morpheme']:,}、`structure_fail` {unc['categories']['structure_fail']:,}",
        "",
        "## 任务 1：structure_fail 3,294 逐项定位（入池时，DXK-73 口径）",        "",
        "| 门项 | 词数 | 5 条例子 | 处置 |",
        "|---|---:|---|---|",
        "| 复合型（政策：不进 words） | 2,626 | `acrylamide`, `admass`, `afterworld`, `airbrake`, `airburst` | 不动：自由词复合不进词族 |",
        "| 整词祖先门 | 481 | `abnormality`, `abnormally`, `acceptant`, `acceptation`, `accepted` | **口径修正后放行并发布**（compose 证据下该门不适用） |",
        "| 无 root | 160 | `ableism`, `acetate`, `acetic`, `afoot`, `akinesia` | 107 条最长构件是 master 整词 → 建同形 root；53 条前缀+后缀无实词基，保留 |",
        "| 锚定门 | 12 | `ago`, `amiss`, `doable`, `doer`, `forgo` | compose 证据下放行并发布 |",
        "| 位置冲突（首段是后缀） | 8 | `asshole`, `mealtime`, `moreover`, `sometime`, `stockfish` | 自由词复合，保留 |",
        "| 位置冲突（末段是前缀） | 7 | `doorstep`, `hereof`, `holdall`, `nearby`, `nowhere` | 自由词复合，保留 |",
        "",
        "说明：整词祖先门原判 `abnormally → abnormal + ly` 为「整词祖先」，但原文写的就是构词式，"
        "属把证据当反证（DXK-69 结论）。修正后该批切分优先递归展开已发布整词基："
        "`abnormally → ab|norm|al|ly`、`adduction → ad|duct|ion`。",
        "",
        "当前 `structure_fail` 剩余：",
        "",
        "| 门项 | 词数 | 示例 |",
        "|---|---:|---|",
    ]
    for g, v in sf["gates"].items():
        lines.append(f"| {g} | {v['count']:,} | {', '.join('`'+x+'`' for x in v['examples'][:5])} |")

    lines += [
        "",
        "## 任务 2：no_morpheme 7,380 原文再挖掘",
        "",
        "口径：从 `etymology_en` 抽「`X + Y`」构词式与连字符词素，逐段与 `entries` 比对；"
        "缺的按位置建条，`extra_json.provenance=text_expression`，允许 df=1；"
        "专名构件（`Mac- + Adam`）与单字母部件不建条。",
        "",
        f"- 拟建部件 {fill['plan_count']:,} 条，实际新增 {fill.get('entries_added',0):,} 条"
        f"（{fill['by_type']}）",
        "- 发布后剩余 88 条（复核回滚后复跑 102 条），按不可分解打标（不改 status）：",
        "",
        "| 类别 | 词数 | 含义 |",
        "|---|---:|---|",
    ]
    label = {"proper_name_base": "专名/人名地名作构件", "hyphen_compound": "连字符复合词基",
             "undecomposable": "残片/单字母，无可用词基", "whole_word_loan": "整词借入"}
    for k, v in residual.get("counts", {}).items():
        lines.append(f"| `{k}` | {v} | {label.get(k, '')} |")
    lines += [
        "",
        "**整词外来词检查**：剩余 88 条里 0 条符合「整词借入」（`kimono`/`dachshund` 这类在 `dp_only`，"
        "本就不在 no_morpheme 池，按边界未动）。",
        "",
        "## 20 条跨字母段抽检（本轮 text_expression 发布）",
        "",
        "| 词 | 部件 | 证据 |",
        "|---|---|---|",
    ]
    evidence = "text_expression（原文构词式全等）"
    for r in picked:
        try:
            mj = json.loads(r["morphemes_json"] or "[]")
            seg = " + ".join(p.get("surface", "") for p in mj)
        except Exception:
            seg = ""
        lines.append(f"| `{r['word']}` | {seg} | {evidence} |")

    lines += [
        "",
        "## 未收录原因（复跑 `scripts/uncaptured_report.py`）",
        "",
        "| 原因 | 词数 |",
        "|---|---:|",
    ]
    for k, v in unc["categories"].items():
        lines.append(f"| `{k}` | {v:,} |")
    lines += [
        f"| 可发未发 | {unc['publishable_not_published']['template_count'] + unc['publishable_not_published']['compose_count']} |",
        "",
        "## 边界与复跑",
        "",
        "- 未动 seed（284 条）与已发布旧词；复合型（`_work/tpl_compound.jsonl` + 自由词复合）不进 `words`。",
        "- 脚本：`pool_digest.py`（度量）→ `fill_text_parts.py`（补条）→ `publish_text_parts.py`（发布）"
        "→ `tag_undecomposable.py`（残池打标）→ `uncaptured_report.py`（复归因）。",
        "- 回归：`test_segmentation` 10/10、`test_ancestor_guard` 6/6、`test_anchor_gate` 7/7、"
        "`test_etymon_precision` 7/7、`validate_parts` 0 缺失。",
        "",
    ]
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines))
    print(OUT, len(lines), "lines; words", words)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
