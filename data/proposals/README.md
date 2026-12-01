# 词素提案（data/proposals/morphemes）

标准依据：`docs/AI-词源扩充标准.md` 第 9 节。**AI 只提交提案，不批准、不建档。**
本目录里的文件不参与任何单词切分，`entries` 表未被改动。

## 本批提案怎么来的

```powershell
python scripts/mine_roots.py --top 250 --min-df 2 --write-proposals --only "ing,ence,ance,ary,ical,tōr,multi,tri,abrogō,aberrō,breviō,norma,abdōmen"
```

`scripts/mine_roots.py` 从 `research` 表已有草稿的 `etymology_en` 原文里抽词形：

1. 只取原文里出现的词形（去掉引号内释义，避免把 gloss 当词形）；
2. 排除已在 `entries`（含 `variants`）里的形式、排除 `master.txt` 里的英语词、排除功能词；
3. 统计每个形式出现在多少条草稿原文里（`df`）、其中多少条当前没有库内词根（`no_root_drafts`）、
   该形式能落在多少个英语单词的拼写上（`stem_match`）；
4. 按 `stem_match → no_root_drafts → df` 排序，人工挑出真正是词素（而非整词祖先）的形式写提案。

每份提案必带三件：**逐字原文摘录**、**可核对链接**、**抓取日期**；`拟议中文` 一律不代写，
由维护者依原文补。

## 本批统计（2026-12-01，基于 408 条草稿）

| 项 | 值 |
|---|---|
| 有 `etymology_en` 的草稿 | 408 |
| 抽出的候选词形（`df ≥ 2`） | 192 |
| 写成提案 | 13（6 后缀 / 2 前缀 / 5 词根候选） |

写成提案的：`-ing`、`-ence`、`-ance`、`-ary`、`-ical`、`-tor`、`multi-`、`tri-`，
以及词根候选 `abrogō→abrog`、`aberrō→aberr`、`breviō→brevi`、`norma→norm`、`abdōmen→abdomin`。

## 已知局限

从单词词源里挖出来的多数是**整词祖先形式**（如 `abattre`、`aborior`、`abeter`），
不是可切分的词根；它们只证明词的来路，不能直接当词根切分。真正要补词根/词缀，
应当按第 9 节直接抓**词素自身**的 Wiktionary 页面（如 `fer`、`-tion`、`port`），
而不是从单词词源反推。本批只把能站住的形式写成提案，其余不写。
