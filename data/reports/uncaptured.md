# 未收录单词原因分类报告

生成时间：2026-12-02 01:05:16　数据库：`data/db/etymology.db`

## 一句话结论

`master.txt` 共 **68,251** 词，已进入 `words` **11,766** 词（覆盖率 **17.24%**），剩余 **56,485** 词未收录。这 5.6 万词里 **大部分不是词根词缀结构**，硬切就是造假；能靠证据发布的量已到顶，约八成词只适合作为词源探源展示，不进词族。

**先纠正一个口径**：父任务的进度说明写「68,251 词已全部处理完毕」，实际不成立。有 **14,512** 个词在 `research` 表里没有记录（从未抓过），另有 **192** 个词有记录但原文为空。这部分不是「没通过门」，而是「没探过源」，要补只能重跑抓取。

## 分类汇总

| 类别 | 含义 | 词数 | 占未收录 |
| --- | --- | ---: | ---: |
| `no_etymology` | 无词源原文 | 14,704 | 26.0% |
| `etymology_junk` | 原文是词源树碎片 | 3,358 | 5.9% |
| `no_morpheme` | 库内缺词素 | 7,380 | 13.1% |
| `structure_fail` | 结构门不过 | 3,294 | 5.8% |
| `dp_only` | 仅有 DP 切分 | 27,745 | 49.1% |
| （可发未发） | 证据与结构门全过、只是没写进 `words` | 4 | 0.0% |
| **合计** |  | **56,485** | **100.0%** |

合计等于未收录总数 56,485，无遗漏。

判定顺序固定为：无原文 → 原文不可用（树碎片）→ 缺部件 → 结构门不过 → 仅 DP。每词只归一类，取最先命中的原因。**与 DXK-72 的 cat1–cat4 不可直接相减**：那批按证据路径分桶，本报告先把「树碎片」和「从未抓取」单拎出来，所以 `dp_only` 比当时的 36,967 少。

## 1. no_etymology：无词源原文

共 **14,704** 词。

| 细分 | 词数 |
| --- | ---: |
| `research` 表里没有该词的行 | 14,512 |
| 有 `research` 行但 `etymology_en` 为空 | 192 |

无原文即无依据，按项目铁律不补写、不硬拆。

## 2. etymology_junk：原文是词源树碎片

共 **3,358** 词。判据：开头 140 字内无句读，却平铺 ≥3 个语言标签（`English … Middle English … Latin … From X + -y.`）。这类是 Wiktionary 词源树被拍平成字符串，不是可读叙述，且摘不出拼接等于单词的构词式。

| 细分 | 词数 |
| --- | ---: |
| 碎片中 DP 能全匹配（无构词式证据，仍不可发） | 1,075 |
| 碎片中 DP 也切不出 | 2,283 |

## 3. no_morpheme：库内缺词素

共 **7,380** 词。原文给出了可用的模板或构词式，但切分所需部件在 `entries` 里没有建档。这是唯一还能靠「补词素」继续扩量的类别，但边际收益已经很低（G 阶段补 502 个部件只换来 1,339 词）。

| 细分 | 词数 |
| --- | ---: |
| 模板路径缺部件 | 20 |
| 构词式路径缺部件 | 7,360 |

缺几个部件：

| 缺件数 | 词数 |
| --- | ---: |
| 1 | 7,137 |
| 2 | 240 |
| 3+ | 3 |

缺得最多的部件（top 20）：

| 部件 | 涉及词数 | 示例 |
| --- | ---: | --- |
| `byte` | 14 | `exabyte`, `exbibyte`, `gibibyte`, `gigabyte` |
| `chemical` | 10 | `biochemical`, `chemically`, `electrochemical`, `immunochemical` |
| `id` | 7 | `arachnid`, `botryoid`, `botryoidal`, `eurypterid` |
| `critical` | 6 | `acritical`, `criticality`, `criticalness`, `hypercritical` |
| `electricity` | 6 | `bioelectricity`, `hydroelectricity`, `photoelectricity`, `piezoelectricity` |
| `saccharide` | 6 | `disaccharide`, `monosaccharide`, `oligosaccharide`, `polysaccharide` |
| `individual` | 6 | `individualise`, `individualist`, `individuality`, `individualization` |
| `plural` | 6 | `pluralisation`, `pluralise`, `pluralist`, `pluralistic` |
| `signal` | 6 | `signalisation`, `signalise`, `signalization`, `signalize` |
| `arc` | 5 | `arccosecant`, `arccotangent`, `arcdegree`, `arcminute` |
| `molecular` | 5 | `bimolecular`, `intermolecular`, `intramolecular`, `macromolecular` |
| `brutal` | 5 | `brutalisation`, `brutalise`, `brutality`, `brutalize` |
| `constitutional` | 5 | `constitutionalise`, `constitutionalist`, `constitutionalize`, `constitutionally` |
| `balance` | 5 | `counterbalance`, `microbalance`, `outbalance`, `overbalance` |
| `country` | 5 | `countryman`, `countryside`, `countrywide`, `countrywoman` |
| `size` | 5 | `downsize`, `outsize`, `oversize`, `resize` |
| `value` | 5 | `eigenvalue`, `overvalue`, `revalue`, `undervalue` |
| `mechanical` | 5 | `electromechanical`, `mechanically`, `nonmechanical`, `photomechanical` |
| `marginal` | 5 | `marginalia`, `marginalise`, `marginality`, `marginalization` |
| `professional` | 5 | `nonprofessional`, `paraprofessional`, `professionalisation`, `semiprofessional` |

## 4. structure_fail：结构门不过

共 **3,294** 词。切分能完整解析（部件齐全、拼接全等），但被某道门挡下。

| 门项 | 词数 |
| --- | ---: |
| 复合型（政策：不进 words） | 2,626 |
| 整词祖先门 | 481 |
| 无 root | 160 |
| 锚定门 | 12 |
| 位置与词素类型冲突（首段是后缀） | 8 |
| 位置与词素类型冲突（末段是前缀） | 7 |

说明：`复合型（政策：不进 words）` 不是质量失败，是项目定位——`rail + way`、`wood + …` 这类自由词复合只留探源展示，不进词族。

带细节的门项（top 20）：

- `复合型（政策：不进 words）`：2,626
- `无 root`：160
- `锚定门：词根表面未在原文以词素位置出现`：10
- `位置与词素类型冲突（首段是后缀）`：8
- `位置与词素类型冲突（末段是前缀）`：7
- `整词祖先门：词根表面 chemistry 以整词形式出现（无连字符），判为整词祖先`：6
- `整词祖先门：词根表面 perfect 以整词形式出现（无连字符），判为整词祖先`：6
- `整词祖先门：词根表面 dynamics 以整词形式出现（无连字符），判为整词祖先`：5
- `整词祖先门：词根表面 international 以整词形式出现（无连字符），判为整词祖先`：5
- `整词祖先门：词根表面 collect 以整词形式出现（无连字符），判为整词祖先`：4
- `整词祖先门：词根表面 national 以整词形式出现（无连字符），判为整词祖先`：4
- `整词祖先门：词根表面 uniform 以整词形式出现（无连字符），判为整词祖先`：4
- `整词祖先门：词根表面 accept 以整词形式出现（无连字符），判为整词祖先`：3
- `整词祖先门：词根表面 attend 以整词形式出现（无连字符），判为整词祖先`：3
- `整词祖先门：词根表面 classical 以整词形式出现（无连字符），判为整词祖先`：3
- `整词祖先门：词根表面 revolution 以整词形式出现（无连字符），判为整词祖先`：3
- `整词祖先门：词根表面 direct 以整词形式出现（无连字符），判为整词祖先`：3
- `整词祖先门：词根表面 dismiss 以整词形式出现（无连字符），判为整词祖先`：3
- `整词祖先门：词根表面 keeper 以整词形式出现（无连字符），判为整词祖先`：3
- `整词祖先门：词根表面 spherical 以整词形式出现（无连字符），判为整词祖先`：3

## 5. dp_only：仅有 DP 切分

共 **27,745** 词。没有模板证据，也没有原文构词式，只能靠 DP 匹配猜切分。

| 细分 | 词数 | 含义 |
| --- | ---: | --- |
| `compound_policy` | 350 | 复合型，按政策不进词族 |
| `dp_no_split` | 0 | DP 也切不出 |
| `dp_residue` | 22,703 | DP 有未匹配残留段 |
| `dp_zero_no_root` | 326 | DP 零残留但无 root |
| `dp_zero_struct_pass` | 411 | DP 零残留、部件全在库、结构门全过（唯一缺口是证据） |
| `dp_zero_struct_fail` | 3,955 | DP 零残留但被其它结构门挡 |

`dp_zero_struct_pass` 这批就是 DXK-72 抽样的「零残留池」：40 条跨字母抽检**错切 25%**，所以整批不放开。它不是「差一点就能发」，而是「再往下只能猜」。

## 附：各类典型词

- `dp_only/dp_residue`：`a`, `aa`, `aah`, `aalii`, `aardvark`
- `dp_only/dp_zero_struct_fail_锚定门`：`abactinal`, `abalone`, `abash`, `abdicable`, `abdicate`
- `no_etymology`：`abamp`, `abashed`, `abatic`, `abbreviated`, `abdominousness`
- `no_morpheme`：`abasement`, `abashment`, `abatement`, `abduction`, `abductor`
- `dp_only/dp_zero_no_root`：`abate`, `abet`, `able`, `ably`, `aby`
- `dp_only/dp_zero_struct_fail_整词祖先门`：`aberrant`, `abolitionism`, `abstractor`, `accustom`, `acknowledge`
- `dp_only/dp_zero_struct_pass`：`aberrate`, `aberration`, `about`, `acanthoid`, `acetone`
- `etymology_junk`：`abhorrer`, `abiogenetic`, `abiogenist`, `abjurer`, `ablaze`
- `structure_fail/无 root`：`ableism`, `acetate`, `acetic`, `afoot`, `akinesia`
- `structure_fail/整词祖先门`：`abnormality`, `abnormally`, `acceptant`, `acceptation`, `accepted`
- `dp_only/compound`：`about-face`, `add-in`, `alee`, `alewife`, `all-embracing`
- `structure_fail/复合型（政策：不进 words）`：`acrylamide`, `admass`, `afterworld`, `airbrake`, `airburst`
- `structure_fail/锚定门`：`ago`, `amiss`, `doable`, `doer`, `forgo`
- `structure_fail/位置与词素类型冲突（首段是后缀）`：`asshole`, `mealtime`, `moreover`, `sometime`, `stockfish`
- `structure_fail/位置与词素类型冲突（末段是前缀）`：`doorstep`, `hereof`, `holdall`, `nearby`, `nowhere`

## 附：可发但未发

模板路径 0 条、构词式路径 4 条在本轮判定中结构门全过但未在 `words` 里。这是发布流程的收尾缺口，不是词源问题。

## 口径与复跑

- 词表：`data/wordlists/master.txt`（WordNet 3.0，68,251 词）
- 证据源：`_work/tpl_affix.jsonl`（词缀型模板）、`_work/tpl_compound.jsonl`（复合型模板）、`research.etymology_en` 原文构词式（`A + B` 拼接全等）
- 结构门：与 `scripts/publish_templates.py` / `scripts/publish_etym_compose.py` / `scripts/evidence_gate.py` 同序（拼接全等 → 部件建档 → ≥1 root → 位置合法 → 残留 → 锚定 → 整词祖先 → 复合政策）
- 复跑：`python scripts/uncaptured_report.py`，输出 `data/reports/uncaptured.json` 与本文件
