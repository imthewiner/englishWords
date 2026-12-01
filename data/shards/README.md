# 分片词表（并行抓取用）

由 `python -X utf8 scripts/make_shards.py` 生成，勿手改；每轮跑完重跑一次即可。

## 去重口径

- 来源词表：`data/wordlists/master.txt`（Princeton WordNet 3.0，68251 词，见 `master.meta.json`）。
- 规范化：小写、去首尾标点、只保留 `[a-z][a-z'\-]{0,40}`，去重后按字母序排序。
- 扣掉 `research` 表已有的词：1208 个（`draft` / `no_source` / `published` 全部状态都算已处理，避免重复抓取）。
- 再扣掉 `words` 表已正式收录的词：300 个。
- 剩余可抓池：**66759** 词。

## 分片规则

- 可抓池按字母序切成 3 段**连续字母区间**，每段 `ceil(66759/3)` = 22253 词。
- 每段只取前 **2000** 词，写成 `shard-01.txt` … `shard-03.txt`。
- 三份文件两两不相交（字母区间不重叠），可同时交给三个 agent 抓，互不重词。
- 段内剩余的词不丢：下轮重跑本脚本时，已抓的词从池里消失，分片自动顺延到后面的字母区间。

## 本轮三份

| 文件 | 词数 | 文件覆盖区间 | 所属字母段（段内词数） |
|---|---|---|---|
| `shard-01.txt` | 2000 | adscititious … antihistamine | adscititious … foglamp（22253） |
| `shard-02.txt` | 2000 | fogsignal … gloss | fogsignal … polysemous（22253） |
| `shard-03.txt` | 2000 | polysemy … puree | polysemy … zymurgy（22253） |

## 限流（429）实测与处理

2026-12-01 在本机（走 127.0.0.1:7890 代理）实测：

- Wikimedia 侧 envoy 限流，429 响应体为 `You are making too many requests to the API.`，带 `Retry-After: 1`；
- 连续请求约 **10–13 次**即撞墙，与词间隔无关（11 秒跑 10 次和 40 秒跑 13 次都撞），像是按 IP 计数的配额；
- 停 **40–45 秒**后恢复 200；直连不通，必须走代理。

因此 `shard_worker.py` 默认 `--on-429 backoff`：撞墙后等 `--block-wait`（默认 45 秒，按次递增，上限 120）再重抓同一个词，
累计超过 `--max-blocks` 次才写 `<db>.blocked` 退出。要严格「一见 429 就停」，加 `--on-429 abort`。403 一律立即停。
`_work/cache` 三路共用，同一个页面只抓一次，能省配额。

**并发实测（2026-12-01，同一代理出口）**：

| 跑法 | 词数 | 总耗时 | 吞吐 | 429 |
|---|---|---|---|---|
| 1 路 | 20 | 169 s | 7.1 词/分 | 2 次 |
| 3 路并发（无其它进程干扰） | 30（8+9+9 有来源 + 4 无来源） | 150 s | 12 词/分 | 7 次 |
| 3 路并发（另有 3 个孤儿进程同时抓） | 18 | 346 s | 3.1 词/分 | 18 次 |

结论：瓶颈是**代理出口 IP 的 Wikimedia 配额**（约 12–13 次请求/分），不是进程数。
3 路无干扰时 12 词/分，跟 1 路的 7–15 词/分在同一量级——并发把同一份配额分成三份，
不会变快；一旦还有别的进程同时抓，三路互相拖到 3 词/分。建议默认 `--lanes 1`，
要并行最多 2 路，并且**跑之前先确认没有别的抓取进程**（`Get-CimInstance Win32_Process`）。
真要提速只能换出口，而 §7.3 明确禁止换代理绕限流。

## 用法

```powershell
# 一条 run 内并行（目录锁管 agent run，不管 run 内的子进程）
python -X utf8 scripts/parallel_fetch.py --limit 10          # 冒烟
python -X utf8 scripts/parallel_fetch.py                     # 三路各抓到底后自动合并进主库拷贝
python -X utf8 scripts/parallel_fetch.py --lanes 1           # 退化成单路
python -X utf8 scripts/parallel_fetch.py --on-429 abort      # 任一路撞限流就全停

# 单路手工跑，写自己的库副本，不碰主库
python -X utf8 scripts/shard_worker.py --shard data/shards/shard-01.txt --db _work/db/shard-01.db

# 全部抓完后，由唯一写库者逐份合并进主库
python -X utf8 scripts/merge_shard.py --shard-db _work/db/shard-01.db
```

纪律：抓取端不提交 git、不写真主库；`_work/db/*.blocked` 存在时该 shard 必须停手（见 §7.3 限流）。

## jsonl 分片抓取通路（沉淀者，2026-12-01 起）

抓取与写库彻底分开，抓取端零数据库访问：

`powershell
# 抓取（可多进程并行，各自只写自己的 jsonl；断点续跑）
python scripts/fetch_shard.py --shard data/shards/shard-01.txt --out data/research/shard-01.jsonl --limit 50

# 入库（唯一写库入口，单事务 + 备份 + admin_log + 判分 + 发布 + 导出）
python scripts/import_shard.py --in data/research/shard-01.jsonl --dry-run
python scripts/import_shard.py --in data/research/shard-01.jsonl
`

执行纪律：

- 抓取进程**只写自己那一个 jsonl**，不连库、不 commit；
- 只有 import_shard.py 写库，导入前自动备份、前后各记一条 dmin_log；
- 切分需要 entries 词素目录，所以放在导入侧做，抓取侧只存原文；
- 429/403：etch_shard.py 默认 backoff（45 秒起、每次递增、上限 120），
  --on-429 abort 则一撞即写 <out>.blocked 并退出码 2；
- 2026-12-01 实测：本机出口 IP 走代理时，连续 10–13 次即触发 Wikimedia envoy 计数配额，
  约 40–45 秒后恢复；直连不通。
