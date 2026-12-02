# AI 词源扩充标准（englishWords）

> 给任何接手本项目的 AI 的唯一操作规范。先完整读完本文，再执行查词、补词源、扩充词根词缀或批量入库。
>
> 版本：1.5 · 更新：2026-12-02 · 适用项目：`D:\000data\002amdyData\000gitData\englishWords`
>
> v1.5 变更（DXK-77，用户授权推定线）：新增 8.5 R12（e + -y）与 8.6 推定切分 `surface_analysis`：
> 对 Wiktionary 无词源段的词按「基底有词源 + 登记后缀 + 词类相容 + 规则还原」推定，首批 2,550 条，
> 补 R12/CVC 后再发 40 条并校正 7 条；`words` 21,126 → 28,780（42.2%，含 DXK-75 连字符复合与 form_of 线）。
> v1.4 变更（DXK-77）：新增 8.5 词形变形规则（R1–R11，逐接缝命名规则 + 派生词基 + 词干变体），
> 吃下 3,241 条（2,562 条规则接缝 + 679 条补导词源后新可发），`words` 17,885 → 21,126（31.0%）；9.2 第 3 条对 derived_base 开口子。
> v1.3 变更（DXK-74）：显式构词式（`A + B + …` 拼接全等）即锚定证据，compose 路径不再适用
> 锚定门与整词祖先门；补 5,962 条 text_expression 词素，`words` 11,766 → 17,885（26.2%，含历史复合词回滚与 11 条恢复）。
> v1.2 变更：DXK-73 收口，写入覆盖率上限与未收录原因口径（第 7.5 节），并把「完成标准」改为
> 「每词有归属、可发布量到顶」，不再把草稿视为待清库存。
>
> v1.1 变更依据：维护者 2026-12-01 授权「全自动，不设人工审核」。原「新词根/词缀提案交维护者审核」条款作废，
> 改为机器按六条硬条件自动建档（见第 9.2 节）；第 8 节发布门改为证据锚定（见第 8 节）。

## 0. 一句话原则

**先查库，再抓原文；只写草稿，过了硬门才发布；没有原文就不写词源，没有词根就不硬拆，AI 不造词。**

本项目所谓“生成单词”，不是让模型创造英文单词，而是把真实存在的单词生成一条**可追溯的词库记录**：单词拼写、构词切分、词根、原文依据、来源链接、审核状态。

---

## 1. 项目坐标

| 项 | 位置 |
|---|---|
| 项目根 | `D:\000data\002amdyData\000gitData\englishWords` |
| SQLite | `data/db/etymology.db` |
| Markdown | `data/md/`（索引、字母、词根、词缀、信息源总表、探源草稿） |
| 词源抓取 | `scripts/wiki.py`、`scripts/research.py` |
| 命令行 | `scripts/etymology_cli.py` |
| Markdown 导出 | `scripts/export_md.py` |
| 后台 | `http://127.0.0.1:8000/admin/` |
| 前台 | `http://127.0.0.1:8000/` |
| Skill | `skills/etymology-research/SKILL.md` |

所有命令默认在项目根执行：

```powershell
cd "D:\000data\002amdyData\000gitData\englishWords"
```

---

## 2. 硬约束（违反即停止）

1. **只能依据已抓取的原文写词源。** 原文可以来自 Wiktionary、Wikipedia、学术出版物或经许可的官方词典；模型记忆、常识、推测都不算来源。
2. **没有原文就写 `no_source`，不得补写。** 不得用“可能来自……”“一般认为……”填空，除非原文本身就这么说，并且保留原文的假说语气。
3. **不得把假说写成定论。** 原文用 `perhaps`、`probably`、`possibly` 时，中文必须保留“可能/或许”；学界存疑的词根继续标 `uncertain`。
4. **不得硬拆单词。** 只有命中库内已有的词根、前缀、后缀才给出切分；没有命中就留空，并标低可信度。
5. **AI 不直接新增词根/词缀到 `entries`。** 新词根/词缀先写成 `data/proposals/morphemes/` 提案，交给维护者审核；详见第 9 节。
6. **不覆盖已发布数据。** 已进入 `words` 的词只读；需要改，先备份数据库并在后台留日志。
7. **不并发写库。** 同一时间只允许一个 `expand` 任务或一个后台批量任务写 SQLite。
8. **所有结论必须同时留痕**：英文原文、站点、页面、链接、抓取日期、来源性质、审核状态。缺一不可。
9. **来源性质必须如实标注。** 当前项目没有 OED / Merriam-Webster 授权数据，Wiktionary 一律是 `community`，对外写「社区编纂 · 非官方」。
10. **AI 只负责查证与起草。** 发布由硬门和后台审核控制；不通过就留在草稿或退回，不得强行入库。

---

## 3. 数据模型

```
entries      词素条目：letter / root / prefix / suffix
words        正式单词：word, pos, gloss_zh, root_id, status
word_parts   构词切分：word_id, seq, morpheme_id, surface, start_pos, end_pos, kind
evidence     信息源：entry_id, label, site, page, url, quote, retrieved_at, tier, status
research     库外词探源草稿：word, etymology_en/zh, source_*, morphemes_json, root_id, confidence, status
research_jobs 批量任务进度
admin_log    后台操作日志
```

状态：

- `entries.status`：`published / draft / rejected`
- `words.status`：当前全部为 `published`
- `evidence.status`：`published / draft / rejected`
- `research.status`：`draft / published / rejected / no_source`

来源性质：

- `official`：官方/授权词典
- `academic`：学术出版物
- `community`：Wiktionary / Wikipedia，**非官方**
- `web`：一般网络来源，**未核实**，默认不自动发布

---

## 4. 启动与健康检查

启动：

```powershell
python -m uvicorn backend.app:app --port 8000 --host 127.0.0.1
```

检查：

```powershell
Invoke-WebRequest -UseBasicParsing http://127.0.0.1:8000/api/health
python scripts/etymology_cli.py status
```

`/api/health` 返回 `{"ok":true,"db":true}` 才继续。若 8000 被占用，先确认旧进程是否是本项目，不要盲目再起一个。

---

## 5. CLI 指令（唯一标准入口）

```powershell
python scripts/etymology_cli.py status
python scripts/etymology_cli.py lookup WORD
python scripts/etymology_cli.py lookup WORD --json --no-ai
python scripts/etymology_cli.py lookup WORD1 WORD2 --json
python scripts/etymology_cli.py expand --file data/wordlists/batch-001.txt --no-ai
python scripts/etymology_cli.py batch --file data/wordlists/batch-001.txt --no-ai
python scripts/etymology_cli.py roots --lang 拉丁语 --limit 80 --json
python scripts/etymology_cli.py sources fer --json
```

| 命令 | 作用 | 写库行为 |
|---|---|---|
| `status` | 统计词素、单词、来源、草稿、AI 状态，并给出 `words_status` / `research_status` / `jobs_running` | 只读 |
| `lookup` | 查一个或多个单词 | 库内只读；库外抓原文后写 `research` 草稿 |
| `expand` | 批量探源，最多 200 个/次，逐个间隔 1.2 秒 | 每个库外词写一条 `research` 草稿 |
| `batch` | 同 `expand`，但必须 `--file` | 同上 |
| `roots` | 列出库内词根，可按语言过滤 | 只读 |
| `sources` | 列出一个词素的全部信息源 | 只读 |

注意事项：

- `--json` 输出机器可读结果；批量 `expand --json` 是逐行 JSON。
- `--no-ai` 强制只保存英文原文。未配置 `ETYMOLOGY_AI_KEY` 时必须使用，避免误以为中文会被生成。
- `lookup` 只对**已发布单词**短路。对已有草稿再执行 `lookup` 会重新抓取并覆盖该草稿；只想查看草稿而不重抓时，用后台或 `GET /api/lookup/{word}`。
- `lookup` / `expand` 都不发布。发布走第 8 节的硬门。
- 一次最多 200 个；超过请拆文件。不要用两个终端同时跑批量。

---

## 6. 单词扩充标准流程

### 第一步：确认单词

从目标词表中取一个词：小写、去标点、只保留 `[a-z][a-z'\-]{0,40}` 的形式。不要收录专有名词、多词短语、缩写、拼写变体堆叠。

### 第二步：先查库

```powershell
python scripts/etymology_cli.py lookup WORD --json --no-ai
```

按结果分流：

- `in_db: true`：已正式收录，直接引用库内 `parts` / `root_id` / `family`，不得重抓、不得改写。
- `status: no_source`：没有可引用原文，记录为缺口，停止。
- `status: draft`：拿到原文与切分后，进入审核；不要直接当正式词条对外讲。
- 已有 `research` 草稿：先看后台，避免重复抓取覆盖。

### 第三步：读原文，不读模型记忆

必须检查这些字段：

- `etymology_en`：英文原文，是否为空，是否只是导航碎片；
- `source_site` / `source_page` / `source_url`：能否打开核对；
- `source_tier` / `source_label`：是否如实标注非官方；
- `morphemes`：每个片段的 `surface` 拼接是否等于单词；
- `root_id`：是否命中库内词根；
- `confidence`：`high / medium / low`，只是机器匹配程度，不是词源学定论。

### 第四步：决定发布还是留草稿

只有通过第 8 节硬门才发布。通不过就保留 `draft`，在 `note` 写清原因；没有来源的标 `no_source`，不得删除痕迹。

### 第五步：同步 Markdown

发布成功后：

```powershell
python scripts/export_md.py
```

确认 `data/md/00-索引.md`、对应单词词根页、`99-信息源总表.md`、`98-探源草稿.md` 已更新。

---

## 7. 批量循环（直到目标词表耗尽）

### 7.1 目标词表

“所有英语单词”不是无限抓取。先确定一个有版本、有出处的目标词表，例如 WordNet、wordfreq、SCOWL 或用户提供的词表，保存为：

```
data/wordlists/master.txt
```

每行一个单词。记录词表名称、版本、许可、总词数。没有目标词表，不允许声称“已覆盖所有英语单词”。

### 7.2 每轮批量

1. 从 `master.txt` 中筛选尚未进入 `words`、也未被标记 `no_source/rejected` 的词；
2. 每 200 个写成一个批次文件，例如 `data/wordlists/batch-001.txt`；
3. 执行：

```powershell
python scripts/etymology_cli.py expand --file data/wordlists/batch-001.txt --no-ai
```

4. 读取 `research` 结果，逐条按第 8 节判断；
5. 通过的发布，不通过的留草稿；
6. 执行 `python scripts/export_md.py`；
7. 记录本轮 `status` 的 `words`、`research_status`、`jobs_running`：新增单词数、草稿数、无来源数、失败数；
8. 下一批。同一时间只跑一个批量任务。

### 7.3 遇到限流

- 出现 429 / 403 / 连接重置：立刻停止本批，等待 30–60 秒，下一批缩到 50 个以内；
- 不要通过换 UA、代理、并发来绕过限流；
- Wikipedia 与 Wiktionary 都按社区站点对待，保留 `community` 性质。

### 7.4 完成标准

当且仅当以下都成立，才可报告“这个目标词表已处理完”：

- `master.txt` 中每个词都处于以下状态之一：
  - 已进入 `words`（正式收录）；
  - `research` 有记录但未过门（`draft`，作为探源展示保留，附原文与切分）；
  - `research.status = no_source`（明确无来源缺口）；
  - `research.status = rejected`（判定不收录）；
- 没有 `running` 的 `research_jobs`；
- `draft` 不是待清库存：草稿是**正常保留态**，过了第 8 节硬门才发布；**禁止为清零而强推**；
- `export_md.py` 已成功执行；
- 统计数字与 `data/db/etymology.db` 一致。

注意：`published: true, added: false` 只表示“作为网络探源公开展示”，**不算正式收录**。只有 `words` 表里有的词，才算进入词族。

判断「处理完」前必须先查有没有从未抓取的词（`research` 无记录）。口径与现状见 7.5。

### 7.5 收录上限与未收录原因（v1.4 更新）

**结论：英语单词不可能全部做词根切分。** 当前 WordNet 3.0 词表 68,251 词，能靠证据进入 `words` 的是
**28,780 词（42.2%）**，其余约六成只能作词源探源展示。这不是进度问题，是英语构词事实；
把非词根词缀结构的词硬切进词族，会污染词根高亮与词族关系，属数据造假。

可发布口径（必须全过，详见第 8 节）：

1. **词缀型模板**：`_work/tpl_affix.jsonl` 的部件拼接全等，部件全在 `entries`；
2. **词源构词式全等**：`etymology_en` 原文写出的 `A + B` 拼接全等，部件全在 `entries`、≥1 root、残留合规；
3. **原文连字符写法 + 结构门**：词根以 `-rog-`/`rog-` 形式出现在原文，过拼接、root、残留、锚定、整词祖先门；
4. **已发布切分递归展开**：构词式里的整词基若已发布且有切分，展开到更深词根后再过门；
5. **词形变形规则**（8.5，DXK-77）：构词式与词形差在已登记接缝规则时，按规则还原后拼接全等；
6. **派生词基 / 词干变体**（8.5，DXK-77）：自由词作派生基底、拉丁/希腊词干挂到英语词基；
7. **推定切分**（8.6，DXK-77，用户授权）：无 Wiktionary 词源段的词按「基底有词源 + 登记后缀 + 词类相容 + 规则还原」推定，标 `provenance=surface_analysis`。

当前未收录 39,471 词的原因分布：

| 原因 | 词数 | 含义 |
|---|---:|---|
| `no_etymology` | 6,741 | Wiktionary 条目本身无 Etymology 段（`etymology_text` 与 `etymology_templates` 皆空） |
| `etymology_junk` | 2,608 | 原文是 Wiktionary 词源树碎片，摘不出构词式 |
| `no_morpheme` | 172 | 模板路径缺部件 35、构词式路径缺部件 157；单字母部件不建条 |
| `structure_fail` | 4,248 | 复合型政策、无 root、位置冲突、残留超标 |
| `dp_only` | 25,405 | 无模板/构词式证据，只能 DP 猜（零残留池抽检错切 25%） |
| 可发未发 | 297 | 旧结构门全过但被 DXK-77 新门（复合词/词类位置/规则证据）拦下 |

五类合计 39,174，加「可发未发」297 = 未收录 39,471 = 68,251 − 28,780，账完全吻合。复跑 `python scripts/uncaptured_report.py` 可重现同一组数。

操作约束：

- **compose 路径的锚定口径**：显式构词式是文本给出的拆分，锚定门与整词祖先门不再适用；
  该放宽只对 compose 路径生效，模板路径与 DP-only 仍按原门（`gate_split(compose_evidence=)`）。
- **复合词复核口径**：kaikki `etymology_templates` 的 `compound`/`com` 名单为权威（现存命中 62 条 / 0.35%）；英语自由词复合一律退回 `draft`，拉丁/希腊词源层复合（`adopt=ad+optō`）不算自由词复合，保留。
- **复合词守卫判据**：自由词 = `master.txt` 内 **且该部件在本词构词式里没有连字符**（`network` 的 `work` 虽有后缀词条，但这里是自由词中心语）；kaikki 白名单只用于定类型，不参与判复合。守卫只挡「两部件均为自由词、无词缀类型、原文无连字符证据」的词。
- **不再放开 DP-only**：零残留池 40 条抽检错切 25%，整批不发布；`dp_only` 只作探源展示。
- **不追求把 `words` 数字做大**：可发布量已到顶，继续扩量只能靠补词素或降低证据标准（禁止）。
- 报告与复跑：`python scripts/uncaptured_report.py`（→ `data/reports/uncaptured.json` + `.md`）、
  `python scripts/verify_export.py`（全量导出 + 计数核对 + 20 条切分抽检）。
- 面向用户的表述必须写「当前词表覆盖率 42.2%」，不得写「已收录所有英语单词」。

---

## 8. 发布硬门

对每条 `research` 草稿逐项检查。

### 8.1 结构条件（必须全过）

- [ ] `etymology_en` 非空，且不是 `Etymology tree` 导航碎片；
- [ ] `source_url` 可打开，能对应到具体词条页面；
- [ ] `source_tier` 为 `community / academic / official`；`web` 必须人工复核后才可发布；
- [ ] `morphemes` 非空；
- [ ] 所有 `surface` 拼接后与单词拼写完全一致（不区分大小写）；
- [ ] 每个 `morpheme.id` 都存在于 `entries`；
- [ ] 至少有一个 `type = root` 的片段；
- [ ] `root_id` 存在于 `entries` 且类型为 `root`。

### 8.2 证据锚定条件（必须过）

- [ ] `research.anchor_ok = 1`。

`anchor_ok` 由 `scripts/evidence_gate.py --apply` 计算：

1. 词根形式（`entries.form` 及其 `variants`）在 `etymology_en` 里以**词素位置**出现——
   独立词形（前后不是字母）、带连字符的写法（`-rog-`、`rog-`、`-rog`），或原文自身的
   连字符切分（`ab- + rog-`）；
2. 若该词根有 `etymon`，**etymon 也必须在原文出现**。

第 2 条不可省：`manhunt` 的 `man` 表面出现在原文（`man + hunt`），但词根 `man` 的 etymon 是
`manus`，原文没有；只查表面会把同形异源放进来。`monument → mon[mono]` 同理。

**例外（v1.3，compose 路径）**：原文写出显式构词式 `A + B + …` 且拼接全等时，
该构词式本身就是词素位置的证据，锚定门与整词祖先门不再适用（`gate_split(..., compose_evidence=True)`）。
`abnormal` 的原文 `ab- + normal` 已说明 `normal` 是构件，不是「整词祖先」。
该例外不适用于模板路径与 DP-only 路径。

### 8.3 confidence 的含义（记录字段，不再判门）

| 值 | 定义 |
|---|---|
| `high` | 有库内词根，且 `anchor_ok = 1` |
| `medium` | 有库内词根，但 `anchor_ok = 0` |
| `low` | 没有库内词根 |

`coverage`（被词库解释掉的字母比例）只写进报告，用于观察词库完备度，**不参与任何发布判定**。

### 8.4 回归用例（口径改动必须复跑）

```powershell
python scripts/test_anchor_gate.py
```

四个用例必须全过：`abandonment`（无根，不可发布）、`manhunt`（etymon `manus` 不在原文，不可发布）、
`monument`（`mon` 误配 `mono`，不可发布）、`abnormal`（`norma` 与 etymon 都在原文，可发布）。

通过后调用发布接口（默认本机无需令牌；设置 `ADMIN_TOKEN` 时加 `X-Admin-Token`）：

```powershell
Invoke-RestMethod -Method Post `
  -Uri "http://127.0.0.1:8000/api/admin/research/<ID>/publish"
```

返回：

- `published: true, added: true`：已写入 `words` 与 `word_parts`，真正进入词族；
- `published: true, added: false`：仅作为网络探源展示，不算正式收录；
- `published: false`：硬门不通过（含 `anchor_ok = 0`），保持草稿，按 `reason` 修正。

**不要**为了“让 added 变 true”去手工往 `words` 插记录，也不要改 `morphemes_json` 来迎合切分。

### 8.5 词形变形规则（v1.4，DXK-77）

英语派生时词干会在接缝处变形，构词式拼接因此不等于词形（`abate + able → abatable`）。
这类边界变体不再靠猜测或编辑距离放行，而是走**逐接缝命名规则**：

**硬约束**

1. 每条接缝只允许一条**已登记**规则；一词最多两处规则接缝；
2. 规则还原后的拼接必须**逐字符**等于词形；
3. 变形规则的证据侧必须是登记词缀：词干变换（R1–R7、R10）要求右部件是真后缀，
   前缀同化（R8）要求左部件是真前缀；
4. 明确不接受 Levenshtein ≤1 / ≤2 这类任意编辑距离。

**规则库**（`data/reports/boundary_rules.json`，由 `scripts/boundary_rules.py` 复跑）

| id | 规则 | 触发 | 例 |
|---|---|---|---|
| R1 | 词尾 e 脱落 | e 结尾 + 元音起首后缀 | `abate + able → abatable` |
| R2 | y → i | 辅音 + y 结尾 + 非 i 起首后缀 | `mangy + ly → mangily` |
| R3 | 词干元音脱落 | 左元音 + 右元音 | `chromo + ia → chromia`、`actor + ess → actress` |
| R4 | y 脱落 | y 结尾 + i 起首后缀 | `academy + ic → academic` |
| R5 | -le → -ly | le 结尾 + ly | `able + ly → ably` |
| R6 | 辅音双写 | 单元音 + 单辅音结尾 + 元音起首后缀 | `spot + y → spotty`、`crystal + ize → crystallize` |
| R7 | f → v | f 结尾 + 复数 s/es | `leaf + s → leaves` |
| R8 | 前缀同化 | 登记前缀的末辅音被同化 | `in + legal → illegal`、`ad + pend → append` |
| R9 | 连接元音 -o- | 组合形式以 -o 结尾 | `bio + logy → biology`（不改写，只登记接缝） |
| R10 | -de + -sion | de 结尾 + sion | `conclude + sion → conclusion` |
| R12 | e 脱落（后接 -y） | 左部件以 e 结尾 + 右部件是 y | `game + y → gamy`、`ice + y → icy` |
| R11 | 地域/历史拼写 | -our/-or、-ise/-ize、-re/-er、clipping | `colour/color`（**单列 `spelling_variants`，不进词族**） |

**验收（K4）**：每规则抽 40 条（跨字母段），机器判错切率 > 5% 即停用该规则并写入
`disabled_rules`。机器判据只看可复核项：部件未建档、无 root、变形规则证据侧不是真词缀、
词干变换的基底不是自由词、接缝处于否定/对照语境。

**派生词基 `derived_base`（K2）**：整词也能作派生基底（`imagine` 类）。四条同时满足才建档：

1. `W ∈ master.txt`；
2. `W` 在 ≥2 个其它词的构词式里作为部件出现；
3. `W` 不是**非自由词素条目**的真前缀（`mon←mono`、`poly←polymer` 这类截断），
   衍生成词（`crystal→crystalline`、`compute→computer`）不算截断；
4. `W` 自身 `etymology_en` 非空。

落库仍是 `type='root'`，`extra_json.provenance='derived_base'`，不改表结构。
`ancestor_guard` 对 `provenance ∈ {derived_base, stem_variant}` 放行；`mon`/`poly`/`ner` 没有
provenance 标记，仍拦。

**词干变体（K3）**：`imagin- ← imāgō / imāgin-em`，落 `data/reports/stem_variants.json`。
结构化证据（kaikki `der`/`bor`/`inh` 模板，或原文给出主格/属格变化）才可发布；只有散文的
只入候选。`imagery = image + -ry` 这类整词派生的先例继续有效；`imagine` 本身按
`image + -ine`（R1）落库，词干变体 `imagin-` 挂在其下，两条证据都记。

### 8.6 推定切分（surface_analysis，v1.5，DXK-77，用户 2026-12-02 授权）

Wiktionary 对大量派生形/屈折形不写 Etymology 段（`aeration`、`aerie`），这些词的词源只存在于
基底词条里。经用户明确授权，允许对这类词做**推定切分**，与原文证据严格分开：

**准入（四条同时满足）**

1. 基底词有 Wiktionary 词源（`research.etymology_en` 非空），且在 `master.txt`；
2. 后缀是 kaikki 已登记的真后缀（`_work/affix_whitelist.json` 的 suffix 集合）；
3. 词类相容：`-ed/-ing` 的基底须是动词，`-ness/-ity` 的基底须是形容词，`-ation/-ment` 的基底须是动词……（脚本 `SUFFIX_POS`）；
4. 接缝只用一条已登记规则，还原后逐字符等于词形。

**首批不做**：`-er/-or` 代理名词（`corner`、`flower`、`tower` 这类「自由词 + -er」假朋友太多），
外来整词（`kimono`）也不做——把整词建 root 等于把词自己当词根，词族会退化成同义词表。

**验收与落库**

- 报告 `data/reports/surface_analysis.json`，含候选、后缀分布、100 条跨字母段抽样与复核结论；
- 100 条**语义复核**错切率 >5% 整批不发（`_work/surface_review.json` 记录 checked/errors/examples）；
- 落库标 `research.note = evidence:surface_analysis | base=… | suffix=…`，`research.anchor_ok=0`，
  基底条目 `extra_json.provenance='surface_analysis'`，`words.added_by='surface_analysis'`；
- 复跑：`python scripts/surface_analysis.py --dry-run` / `--apply`。

首批实测：13,063 个无词源词 → 2,569 条候选 → 抽 100 条复核错切 2 条（2%）→ 发布 2,550 条。
后续补 R12（e + -y）与 `-ed/-ing` 的 CVC 双写约束后：新增 40 条（抽 40 条错 1 条）、
并用新判据校正已发布的 7 条推定切分（`factorise → factor+ise`、`gamy → game+y` 等）。
`--repair` 可随时按当前判据重算并校正 surface_analysis 切分。

---

## 9. 词根 / 词缀扩充

### 9.1 先查现有词根或词缀

```powershell
python scripts/etymology_cli.py roots --lang 拉丁语 --limit 80 --json
python scripts/etymology_cli.py roots --lang 古希腊语 --limit 80 --json
python scripts/etymology_cli.py sources fer --json
```

`sources` 返回该词素的所有 `evidence`：标签、站点、页面、链接、原文、抓取日期、性质、状态、备注。

### 9.2 词库中没有的新词根/词缀（v1.1：候选只取连字符词素 + 机器审核）

**候选来源**：只从 `etymology_en` 里取**连字符形式的束缚词素**——Wiktionary 用 `ab-`、`-rog-`、
`-ation` 这种写法标的是词素；整词祖先（`abattre`、`aborior`）从不带连字符，这条规则天然把噪声挡在外面，
比 `df` 阈值可靠。

提取规则（`scripts/mine_roots.py`，无人工环节）：

1. 只取原文中带连字符的写法（`ab-` / `-rog-` / `fer-`），独立词形也接受，但必须能落在词素位置；
2. `df ≥ 2`——单次证成的词素是同形异源高发区，**不放宽到 1**；
3. 不等于 `master.txt` 里的任何英语词（排除整词祖先），**除非满足 8.5 的 derived_base 四条**
   （自由词作派生基底：`imagine`、`crystal`、`educate`）；
4. 词形长度 ≥ 3；
5. 能回填 ≥ 2 条草稿：前缀在词首、后缀在词尾、词根在词中。

**审核**（`scripts/review_proposals.py`，机器执行，无人工档）：

六条硬条件全过才写 `entries`：

1. 原文非空，且候选词形在原文里逐字出现（忽略大小写，允许连字符变体）；
2. `source_url` 可打开且指向具体词条页；
3. 语言阶段在原文里明写，不靠推断（比对 `entries.language_en`，见 9.4）；
4. 与现有 `entries` 归一化后不重名；
5. 能回填 ≥2 条已有草稿的切分；
6. 写入前备份库，写入后 `evidence` 记一条（site/page/url/quote/retrieved_at/tier=community）并记 `admin_log`。

单次新增 ≤200；建档后随机抽 10%（不足 3 条抽 3 条）重抓 `source_url` 校验 quote 仍是 Etymology 段子串，
不通过率 >10% 则整批回滚并写 `admin_log`。

提案文件仍落在：

```
data/proposals/morphemes/root-<id>.md
data/proposals/morphemes/prefix-<id>.md
data/proposals/morphemes/suffix-<id>.md
```

提案模板：

```markdown
---
type: root              # root / prefix / suffix
form: fer
id: fer                 # 小写，避免与现有 id 冲突
language: 拉丁语
status: pending
source_site: en.wiktionary.org
source_page: fer
source_url: https://en.wiktionary.org/wiki/fer
retrieved_at: 2026-12-01
---

## 原文摘录

> 逐字粘贴抓取到的原文；不要改写、不要摘要替代原文。

## 拟议中文

只写原文能支撑的内容；原文没有的年代、语言阶段、学者观点不得补写。

## 关联单词

- transfer
- refer
- fertile

## 审核意见

- [ ] 原文可核对
- [ ] 词形与语言阶段一致
- [ ] 不与现有词根重复
- [ ] 同意建档
```

维护者审核后，按项目既定的种子/数据库变更流程建档；建档后重新导出 Markdown。AI 只能提交提案，不能自行批准。

### 9.3 词缀与词根同等对待

前缀、后缀也必须有原文、站点、页面、链接和抓取日期。不得因为“常见”就跳过来源。词缀的变体（如 `in-` 的 `im-/il-/ir-`）必须来自原文或库内既有 `variants`，不得凭语感补。

---

## 10. 异常处理

| 现象 | 处理 |
|---|---|
| `no_source` | 记录缺口，不发布，不推断；换词条页面/语言章节重试一次后仍无来源就结案 |
| `already in db` | 停止，不改写；需要补充来源就在后台加 `evidence` |
| 已有 `draft` | 先看后台；重新 `lookup` 会覆盖草稿，确认需要刷新才执行 |
| 429 / 403 | 停批，等待 30–60 秒，缩小批次；不得绕过 |
| 数据库锁 | 确认没有第二个批量任务；等待当前任务结束，不删 `-journal` |
| 切分拼不回单词 | 不发布；这是硬错误，修数据或留草稿 |
| 没有库内词根 | 不硬拆；只能作为网络探源展示，不能进词族 |
| 服务未启动 | 先启动后端；不要用 `file://` 直接打开前端当正式验收 |

---

## 11. 给 AI 的开场指令（可直接粘贴）

```text
你负责 englishWords 项目的词源扩充。请先完整读取
D:\000data\002amdyData\000gitData\englishWords\docs\AI-词源扩充标准.md，
然后严格按其中的 CLI 命令、发布硬门和来源标准执行。

要求：
1. 先 python scripts/etymology_cli.py status 和 health 检查，确认服务与数据库可用；
2. 每个词先 lookup，已在库的只读，库外的才抓原文；
3. 只依据 etymology_en 与可核对来源写中文，没有原文就报 no_source，不得凭记忆补写；
4. 不硬拆没有库内词根的单词；不直接新增词根/词缀，只写提案；
5. 发布前逐条通过第 8 节硬门，只把 added=true 计入正式收录；
6. 每批最多 200 词，单写入、限速，遇 429 停批等待；
7. 每批结束运行 export_md.py，并汇报 status 计数、新增、草稿、无来源、失败、待审；
8. 不要声称覆盖“所有英语单词”，只声称覆盖当前目标词表并给出词表名称与版本。
```

---

## 12. 交付前验收清单

- [ ] `/api/health` 返回 `{"ok":true,"db":true}`；
- [ ] `python scripts/etymology_cli.py status` 能正常输出；
- [ ] 新增单词都有 `research` 记录，且 `etymology_en` 非空（除 `no_source`）；
- [ ] 每条正式单词的 `word_parts` 拼接等于单词；
- [ ] 每条正式单词至少有一个库内 `root`；
- [ ] 所有来源都有 `site / page / url / retrieved_at / tier / status`；
- [ ] 非官方来源在前台显示「非官方」徽章，链接可点；
- [ ] `python scripts/export_md.py` 成功，Markdown 与数据库一致；
- [ ] `python scripts/verify_export.py` 全过（索引/草稿/信息源计数一致 + 抽 20 条切分拼接与 root 正确）；
- [ ] `python scripts/uncaptured_report.py` 已生成未收录原因报告，五类计数 + 可发未发 = 未收录总数；
- [ ] 没有并发写入、没有残留 `running` 任务；
- [ ] 汇报中写明目标词表名称、版本、总词数、已处理数、正式收录数、缺口数。

**最后一条：不能证明的，不要写。写不出原文的，就写“未找到可引用词源”。**
