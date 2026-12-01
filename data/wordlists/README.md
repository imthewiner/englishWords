# 目标词表（data/wordlists）

标准依据：`docs/AI-词源扩充标准.md` 第 7.1 节。没有带版本的目标词表，不得声称「已覆盖所有英语单词」。
本目录只声明覆盖**当前目标词表**，不外推。

## master.txt

| 项 | 值 |
|---|---|
| 词表名称 | Princeton WordNet |
| 版本 | 3.0（2006） |
| 许可 | WordNet License（Princeton University，可自由使用/修改/分发，需保留版权声明），全文见 `WORDNET-LICENSE.txt` |
| 来源 | https://wordnetcode.princeton.edu/3.0/WNdb-3.0.tar.gz |
| 抓取日期 | 2026-12-01 |
| 原始词元 | 149,229 |
| 总词数 | 68,251（见 `master.meta.json`） |

### 生成方式

```powershell
python scripts/build_wordlist.py          # 用 _work/wordnet 缓存，缺失则下载
python scripts/build_wordlist.py --force  # 强制重新下载解包
```

脚本从 `WNdb-3.0` 的 `data.noun / data.verb / data.adj / data.adv` 解析全部 lemma，按标准第 6 节第一步过滤：

- 只保留 `^[a-z][a-z'\-]{0,40}$`：小写、ASCII、无空格；
- 丢弃 64,262 条多词短语（WordNet 用 `_` 连接，如 `New_York`）；
- 丢弃 15,585 条首字母大写条目（专有名词，如 `Thales`、`Calopogon`）；
- 丢弃 853 条带括号/句点的标注形式（如 `hearing(a)`、`e.g.`）；
- 去重后按字母序排列，每行一个单词。

### 口径说明

- 收录粒度是**词元（lemma）**，不含屈折形式（`ran`、`children` 不单列，其词源归入 `run`、`child`）。需要覆盖屈折形式时另起一个新版本词表，不在此表内混入。
- WordNet 3.0 不含专有名词、缩写、拼写变体堆叠，与标准第 6 节第一步一致。
- 本表是**拼写词表**，不含释义与词源；释义与词源一律来自 Wiktionary 原文，按第 8 节硬门审核。

## 批次

```powershell
python scripts/make_batch.py --report                 # 覆盖进度（不写文件）
python scripts/make_batch.py --index 1 --count 200    # 生成 batch-001.txt
python scripts/etymology_cli.py expand --file data/wordlists/batch-001.txt --no-ai
python scripts/export_md.py
```

`make_batch.py` 的排除规则：已在 `words` 表的词、已在 `research` 表（任何状态）的词都不再进批次，
避免重复抓取覆盖草稿（标准第 5 节、第 10 节）。单批次 ≤200 词，单写入，遇 429 立即停批（第 7.3 节）。

## 文件

| 文件 | 说明 |
|---|---|
| `master.txt` | 目标词表，每行一个单词 |
| `master.meta.json` | 名称 / 版本 / 许可 / 来源 / 抓取日期 / 总词数 / 过滤规则 |
| `WORDNET-LICENSE.txt` | WordNet 3.0 许可全文 |
| `batch-NNN.txt` | 按批生成的待探源词表 |
