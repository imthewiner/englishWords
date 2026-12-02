# 未收录单词原因分类报告

生成时间：2026-12-02 17:01:31　数据库：`data/db/etymology.db`

## 一句话结论

`master.txt` 共 **68,251** 词，已进入 `words` **33,011** 词（覆盖率 **48.37%**），剩余 **35,240** 词未收录。这 3.5 万词里 **大部分不是词根词缀结构**，硬切就是造假；能靠证据发布的量已到顶，约七成词只适合作为词源探源展示，不进词族。

**先纠正一个口径**：父任务的进度说明写「68,251 词已全部处理完毕」，实际不成立。有 **0** 个词在 `research` 表里没有记录（从未抓过），另有 **6,741** 个词有记录但原文为空。这部分不是「没通过门」，而是「没探过源」，要补只能重跑抓取。

## 分类汇总

| 类别 | 含义 | 词数 | 占未收录 |
| --- | --- | ---: | ---: |
| `no_etymology` | 无词源原文 | 6,741 | 19.1% |
| `etymology_junk` | 原文是词源树碎片 | 2,608 | 7.4% |
| `no_morpheme` | 库内缺词素 | 126 | 0.4% |
| `structure_fail` | 结构门不过 | 354 | 1.0% |
| `dp_only` | 仅有 DP 切分 | 25,405 | 72.1% |
| （可发未发） | 证据与结构门全过、只是没写进 `words` | 6 | 0.0% |
| **合计** |  | **35,240** | **100.0%** |

合计等于未收录总数 35,240，无遗漏。

判定顺序固定为：无原文 → 原文不可用（树碎片）→ 缺部件 → 结构门不过 → 仅 DP。每词只归一类，取最先命中的原因。**与 DXK-72 的 cat1–cat4 不可直接相减**：那批按证据路径分桶，本报告先把「树碎片」和「从未抓取」单拎出来，所以 `dp_only` 比当时的 36,967 少。

## 1. no_etymology：无词源原文

共 **6,741** 词。

| 细分 | 词数 |
| --- | ---: |
| `research` 表里没有该词的行 | 0 |
| 有 `research` 行但 `etymology_en` 为空 | 6,741 |

无原文即无依据，按项目铁律不补写、不硬拆。

## 2. etymology_junk：原文是词源树碎片

共 **2,608** 词。判据：开头 140 字内无句读，却平铺 ≥3 个语言标签（`English … Middle English … Latin … From X + -y.`）。这类是 Wiktionary 词源树被拍平成字符串，不是可读叙述，且摘不出拼接等于单词的构词式。

| 细分 | 词数 |
| --- | ---: |
| 碎片中 DP 能全匹配（无构词式证据，仍不可发） | 1,424 |
| 碎片中 DP 也切不出 | 1,184 |

## 3. no_morpheme：库内缺词素

共 **126** 词。原文给出了可用的模板或构词式，但切分所需部件在 `entries` 里没有建档。这是唯一还能靠「补词素」继续扩量的类别，但边际收益已经很低（G 阶段补 502 个部件只换来 1,339 词）。

| 细分 | 词数 |
| --- | ---: |
| 模板路径缺部件 | 12 |
| 构词式路径缺部件 | 114 |

缺几个部件：

| 缺件数 | 词数 |
| --- | ---: |
| 1 | 122 |
| 2 | 4 |
| 3+ | 0 |

缺得最多的部件（top 20）：

| 部件 | 涉及词数 | 示例 |
| --- | ---: | --- |
| `latin` | 2 | `latinate`, `latinize` |
| `actinozoa` | 1 | `actinozoan` |
| `afghan` | 1 | `afghani` |
| `andes` | 1 | `andesite` |
| `anthozoa` | 1 | `anthozoan` |
| `aliasing` | 1 | `antialiasing` |
| `aplacophora` | 1 | `aplacophoran` |
| `arab` | 1 | `arabesque` |
| `archosauria` | 1 | `archosaurian` |
| `argo` | 1 | `argonaut` |
| `austen` | 1 | `austenite` |
| `beep` | 1 | `beeper` |
| `bev` | 1 | `bevatron` |
| `bilharz` | 1 | `bilharziasis` |
| `boskop` | 1 | `boskopoid` |
| `bougainville` | 1 | `bougainvillea` |
| `boysen` | 1 | `boysenberry` |
| `buckminster` | 1 | `buckminsterfullerene` |
| `fuller` | 1 | `buckminsterfullerene` |
| `carnot` | 1 | `carnotite` |

## 4. structure_fail：结构门不过

共 **354** 词。切分能完整解析（部件齐全、拼接全等），但被某道门挡下。

| 门项 | 词数 |
| --- | ---: |
| 无 root | 256 |
| 复合型（政策：不进 words） | 89 |
| 位置与词素类型冲突（末段是前缀） | 8 |
| 位置与词素类型冲突（首段是后缀） | 1 |

说明：`复合型（政策：不进 words）` 不是质量失败，是项目定位——`rail + way`、`wood + …` 这类自由词复合只留探源展示，不进词族。

带细节的门项（top 20）：

- `无 root`：256
- `复合型（政策：不进 words）`：89
- `位置与词素类型冲突（末段是前缀）`：8
- `位置与词素类型冲突（首段是后缀）`：1

## 5. dp_only：仅有 DP 切分

共 **25,405** 词。没有模板证据，也没有原文构词式，只能靠 DP 匹配猜切分。

| 细分 | 词数 | 含义 |
| --- | ---: | --- |
| `compound_policy` | 318 | 复合型，按政策不进词族 |
| `dp_no_split` | 0 | DP 也切不出 |
| `dp_residue` | 18,355 | DP 有未匹配残留段 |
| `dp_zero_no_root` | 512 | DP 零残留但无 root |
| `dp_zero_struct_pass` | 551 | DP 零残留、部件全在库、结构门全过（唯一缺口是证据） |
| `dp_zero_struct_fail` | 5,669 | DP 零残留但被其它结构门挡 |

`dp_zero_struct_pass` 这批就是 DXK-72 抽样的「零残留池」：40 条跨字母抽检**错切 25%**，所以整批不放开。它不是「差一点就能发」，而是「再往下只能猜」。

## 附：各类典型词

- `dp_only/dp_residue`：`a`, `aa`, `aah`, `aalii`, `aardvark`
- `dp_only/dp_zero_struct_fail_锚定门`：`abactinal`, `abalone`, `abash`, `abbot`, `abdicable`
- `no_etymology`：`abamp`, `abatic`, `abdominousness`, `able-bodism`, `ablism`
- `dp_only/dp_zero_struct_fail_整词祖先门`：`abampere`, `abaxial`, `aberrant`, `abetment`, `abolitionism`
- `dp_only/dp_zero_no_root`：`abate`, `abator`, `abet`, `able`, `aby`
- `dp_only/dp_zero_struct_pass`：`aberrate`, `aberration`, `accessary`, `accommodator`, `acquit`
- `etymology_junk`：`abhorrer`, `abiogenetic`, `abiogenist`, `abjurer`, `ablaze`
- `dp_only/compound`：`about`, `aeciospore`, `airdrop`, `airship`, `alee`
- `structure_fail/无 root`：`acapnotic`, `acetate`, `acetic`, `acromicria`, `adipose`
- `structure_fail/位置与词素类型冲突（末段是前缀）`：`acetaminophen`, `coeliac`, `elsewhere`, `hereof`, `nowhere`
- `structure_fail/复合型（政策：不进 words）`：`acrylamide`, `addlepated`, `amidship`, `anyhow`, `anywhere`
- `no_morpheme`：`actinozoan`, `afghani`, `andesite`, `anthozoan`, `antialiasing`
- `structure_fail/位置与词素类型冲突（首段是后缀）`：`linseed`

## 附：可发但未发

模板路径 0 条、构词式路径 6 条在本轮判定中结构门全过但未在 `words` 里。这是发布流程的收尾缺口，不是词源问题。

## 口径与复跑

- 词表：`data/wordlists/master.txt`（WordNet 3.0，68,251 词）
- 证据源：`_work/tpl_affix.jsonl`（词缀型模板）、`_work/tpl_compound.jsonl`（复合型模板）、`research.etymology_en` 原文构词式（`A + B` 拼接全等）
- 结构门：与 `scripts/publish_templates.py` / `scripts/publish_etym_compose.py` / `scripts/evidence_gate.py` 同序（拼接全等 → 部件建档 → ≥1 root → 位置合法 → 残留 → 锚定 → 整词祖先 → 复合政策）
- 复跑：`python scripts/uncaptured_report.py`，输出 `data/reports/uncaptured.json` 与本文件
