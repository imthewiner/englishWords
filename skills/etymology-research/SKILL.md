---
name: etymology-research
description: 英语词源查询与批量探源。当用户询问某个英语字母、词根、词缀或单词的来源，要求核对词源原文与来源链接，或提供单词表要求逐个查源、扩充词源库时使用。所有结论必须来自已抓取并留存链接的原文，禁止凭记忆补写。
---

# 英语词源研究（Etymology Research）

## 适用场景

- 「这个单词从哪来」「fer 这个词根什么意思」「trans- 的来源」
- 核对某个词素/单词的词源原文、来源站点与链接
- 用户给出一批单词，要求逐个查找来源并入库
- 需要把探源结果保存为草稿，供后台审核后进入正式词族

## 项目位置

- 项目根：`D:\000data\002amdyData\000gitData\englishWords`
- 数据库：`data/db/etymology.db`（SQLite：entries / words / word_parts / evidence / research）
- CLI：`scripts/etymology_cli.py`
- 后台：`http://127.0.0.1:8000/admin/`
- 前台：`http://127.0.0.1:8000/`

所有命令都在项目根执行：

```powershell
cd "D:\000data\002amdyData\000gitData\englishWords"
```

## 硬性规则

1. **先查库，再联网。** 已收录的词只读数据库，不重复抓取。
2. **没有原文就不写词源。** CLI 的 `research.py` 只从 Wiktionary 英语 Etymology 章节取原文；抓不到就返回 `no_source`，此时只能回答“未找到可引用词源”，不得猜测。
3. **区分来源性质。** 现有来源全部是社区编纂（`community`，Wiktionary）或一般网络（`web`），对外必须标注「非官方」，并给出可核对链接。
4. **切分不硬拆。** 只有匹配到库内已知词根才给出词素切分；无词根时不切分。覆盖率与 confidence 仅表示机器匹配程度，不等于词源学定论。
5. **中文只能转述原文。** 配置了 AI 时才生成中文总结；未配置时中文留空，标注「待校订」。不得把假说写成定论。
6. **发布权在后台。** CLI/Skill 只写 `research` 草稿；是否进入 `words` 词族由 `/admin/` 审核发布。

## 标准工作流

### 1. 判断库内还是库外

```powershell
python scripts/etymology_cli.py status
python scripts/etymology_cli.py lookup fer
python scripts/etymology_cli.py lookup transfer --json
```

- `in_db: true`：直接引用词库中的构词切分与词族，不重新抓取。
- `status: draft`：已有网络探源草稿，引用时标注「非官方 · 待校订」并附来源链接。
- `status: no_source`：没有可引用原文，明确说明缺口。

### 2. 查词素的信息源（字母 / 词根 / 前缀 / 后缀）

```powershell
python scripts/etymology_cli.py sources fer
python scripts/etymology_cli.py sources trans --json
```

输出包含：来源标签、站点、页面、抓取日期、性质（tier/status）、原文摘录、备注。
引用原文时保持原样，不改写引号内的内容；可在前面加中文解释，但必须能逐句对应。

### 3. 库外单词探源

```powershell
python scripts/etymology_cli.py lookup serendipity
```

结果会写入 `research` 表（draft）。汇报时至少包含：

- 单词与词性 / 释义（有则写，无则留空）
- 词源原文摘录（英文，注明来源站与页面）
- 机器切分与核心词根（若有）
- 来源性质与链接
- 明确写出「草稿，待后台审核」

### 4. 单词表批量探源

```powershell
python scripts/etymology_cli.py expand --file words.txt
python scripts/etymology_cli.py expand invisible deportation serendipity
```

- 每行一个或用空格/逗号分隔，单次最多 200 个。
- 默认每个词间隔 1.2 秒，避免 Wiktionary 限流；失败会记录并继续。
- 结果逐个写入 `research` 草稿，不自动发布。

### 5. 查词根目录

```powershell
python scripts/etymology_cli.py roots --limit 80
python scripts/etymology_cli.py roots --lang 古希腊语
```

用于回答「有哪些表示‘写’的词根」「希腊词根有哪些」这类结构性问题；再按 id 调 `sources` 取原文。

## 回答模板

```text
单词/词素：fer-
含义：携带；承受（拉丁语 ferre）
词源：<中文转述，必须来自下方原文>
原文："<逐字摘录>"
来源：en.wiktionary.org / fer（社区编纂 · 非官方）
链接：<CLI 输出的 source_url 或 sources 里的 link>
切分：trans-(前缀) | fer(词根)
状态：正式词库 / 网络探源草稿（待校订）
```

没有把握时，只给「已查到的事实 + 原文 + 链接」，不要补写语言阶段、年代或学者观点。

## 与后台的关系

- 后台信息源页：新增/编辑/删除 evidence，可把 `web` 来源改为 `community` 或 `official`。
- 后台探源记录：校订中文、修正词根、发布到词族。
- 发布条件：词素切分能完整拼回单词，且核心词根存在于词库；否则只作为网络探源展示。

## 环境变量（可选）

```powershell
$env:ETYMOLOGY_AI_BASE = "https://api.openai.com/v1"
$env:ETYMOLOGY_AI_KEY  = "sk-..."
$env:ETYMOLOGY_AI_MODEL = "gpt-4o-mini"
```

未配置时 CLI 与后台都只保留英文原文，不生成中文。
