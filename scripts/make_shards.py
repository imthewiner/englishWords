"""生成 data/shards/shard-XX.txt 分片词表，并同步写 data/shards/README.md。

用法：
  python -X utf8 scripts/make_shards.py
  python -X utf8 scripts/make_shards.py --parts 3 --cap 2000
  python -X utf8 scripts/make_shards.py --db _work/db/merge-test.db --dry-run

口径（写进 README，避免下轮各说各话）：
- 池 = master.txt 里规范化的词（小写、去标点、只留 [a-z][a-z'\\-]{0,40}、去重、按字母序），
  扣掉主库 research 表已有的词（含 draft/no_source/published 全部状态，因为都算「已处理过」），
  再扣掉 words 表已正式收录的词。
- 池按字母序切成 --parts 段连续区间（每段 ceil(N/parts) 词）；
  每段取前 --cap 个词写成 shard-XX.txt。
- 每轮跑完后重跑本脚本即可：已抓的词自动从池里消失，分片顺延到后面的字母区间。
"""
from __future__ import annotations

import argparse
import math
import os
import re
import sqlite3
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MASTER = os.path.join(ROOT, "data", "wordlists", "master.txt")
MAIN_DB = os.path.join(ROOT, "data", "db", "etymology.db")
OUT_DIR = os.path.join(ROOT, "data", "shards")

WORD_RE = re.compile(r"^[a-z][a-z'\-]{0,40}$")


def load_master(path: str) -> list[str]:
    out: list[str] = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            w = line.strip().lower().strip(".,;:!?\"'“”‘’()（）[]")
            if w and WORD_RE.match(w):
                out.append(w)
    return sorted(set(out))


def db_words(path: str) -> tuple[set[str], set[str]]:
    con = sqlite3.connect(path, timeout=30)
    try:
        research = {r[0] for r in con.execute("select word from research")}
        words = {r[0] for r in con.execute("select word from words")}
    finally:
        con.close()
    return research, words


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    ap = argparse.ArgumentParser(description="生成分片词表")
    ap.add_argument("--master", default=MASTER)
    ap.add_argument("--db", default=MAIN_DB)
    ap.add_argument("--out-dir", default=OUT_DIR)
    ap.add_argument("--parts", type=int, default=3)
    ap.add_argument("--cap", type=int, default=2000)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    master = load_master(args.master)
    research, words = db_words(args.db)
    pool = [w for w in master if w not in research and w not in words]

    n = len(pool)
    block = math.ceil(n / args.parts) if n else 0
    shards: list[dict] = []
    for i in range(args.parts):
        seg = pool[i * block:(i + 1) * block]
        picked = seg[: args.cap]
        shards.append({
            "index": i + 1,
            "range": (seg[0], seg[-1]) if seg else ("", ""),
            "file_range": (picked[0], picked[-1]) if picked else ("", ""),
            "segment": len(seg),
            "words": picked,
        })

    print(f"[pool] master {len(master)} 词，research {len(research)}，words {len(words)} → 可抓 {n} 词")
    print(f"[split] {args.parts} 段，每段 {block} 词，每段取前 {args.cap} 词")

    if not args.dry_run:
        os.makedirs(args.out_dir, exist_ok=True)
        for s in shards:
            path = os.path.join(args.out_dir, f"shard-{s['index']:02d}.txt")
            with open(path, "w", encoding="utf-8", newline="\n") as f:
                f.write("\n".join(s["words"]) + ("\n" if s["words"] else ""))
            print(f"[write] {path}  {len(s['words'])} 词  "
                  f"{s['file_range'][0] or '-'} … {s['file_range'][1] or '-'}")

        readme = os.path.join(args.out_dir, "README.md")
        lines = [
            "# 分片词表（并行抓取用）",
            "",
            "由 `python -X utf8 scripts/make_shards.py` 生成，勿手改；每轮跑完重跑一次即可。",
            "",
            "## 去重口径",
            "",
            f"- 来源词表：`data/wordlists/master.txt`（Princeton WordNet 3.0，{len(master)} 词，见 `master.meta.json`）。",
            "- 规范化：小写、去首尾标点、只保留 `[a-z][a-z'\\-]{0,40}`，去重后按字母序排序。",
            f"- 扣掉 `research` 表已有的词：{len(research)} 个（`draft` / `no_source` / `published` 全部状态都算已处理，避免重复抓取）。",
            f"- 再扣掉 `words` 表已正式收录的词：{len(words)} 个。",
            f"- 剩余可抓池：**{n}** 词。",
            "",
            "## 分片规则",
            "",
            f"- 可抓池按字母序切成 {args.parts} 段**连续字母区间**，每段 `ceil({n}/{args.parts})` = {block} 词。",
            f"- 每段只取前 **{args.cap}** 词，写成 `shard-01.txt` … `shard-{args.parts:02d}.txt`。",
            "- 三份文件两两不相交（字母区间不重叠），可同时交给三个 agent 抓，互不重词。",
            "- 段内剩余的词不丢：下轮重跑本脚本时，已抓的词从池里消失，分片自动顺延到后面的字母区间。",
            "",
            "## 本轮三份",
            "",
            "| 文件 | 词数 | 文件覆盖区间 | 所属字母段（段内词数） |",
            "|---|---|---|---|",
        ]
        for s in shards:
            lines.append(
                f"| `shard-{s['index']:02d}.txt` | {len(s['words'])} | "
                f"{s['file_range'][0] or '—'} … {s['file_range'][1] or '—'} | "
                f"{s['range'][0] or '—'} … {s['range'][1] or '—'}（{s['segment']}） |"
            )
        lines += [
            "",
            "## 限流（429）实测与处理",
            "",
            "2026-12-01 在本机（走 127.0.0.1:7890 代理）实测：",
            "",
            "- Wikimedia 侧 envoy 限流，429 响应体为 `You are making too many requests to the API.`，带 `Retry-After: 1`；",
            "- 连续请求约 **10–13 次**即撞墙，与词间隔无关（11 秒跑 10 次和 40 秒跑 13 次都撞），像是按 IP 计数的配额；",
            "- 停 **40–45 秒**后恢复 200；直连不通，必须走代理。",
            "",
            "因此 `shard_worker.py` 默认 `--on-429 backoff`：撞墙后等 `--block-wait`（默认 45 秒，按次递增，上限 120）再重抓同一个词，",
            "累计超过 `--max-blocks` 次才写 `<db>.blocked` 退出。要严格「一见 429 就停」，加 `--on-429 abort`。403 一律立即停。",
            "`_work/cache` 三路共用，同一个页面只抓一次，能省配额。",
            "",
            "**并发实测（2026-12-01，同一代理出口）**：",
            "",
            "| 跑法 | 词数 | 总耗时 | 吞吐 | 429 |",
            "|---|---|---|---|---|",
            "| 1 路 | 20 | 169 s | 7.1 词/分 | 2 次 |",
            "| 3 路并发（无其它进程干扰） | 30（8+9+9 有来源 + 4 无来源） | 150 s | 12 词/分 | 7 次 |",
            "| 3 路并发（另有 3 个孤儿进程同时抓） | 18 | 346 s | 3.1 词/分 | 18 次 |",
            "",
            "结论：瓶颈是**代理出口 IP 的 Wikimedia 配额**（约 12–13 次请求/分），不是进程数。",
            "3 路无干扰时 12 词/分，跟 1 路的 7–15 词/分在同一量级——并发把同一份配额分成三份，",
            "不会变快；一旦还有别的进程同时抓，三路互相拖到 3 词/分。建议默认 `--lanes 1`，",
            "要并行最多 2 路，并且**跑之前先确认没有别的抓取进程**（`Get-CimInstance Win32_Process`）。",
            "真要提速只能换出口，而 §7.3 明确禁止换代理绕限流。",
            "",
            "## 用法",
            "",
            "```powershell",
            "# 一条 run 内并行（目录锁管 agent run，不管 run 内的子进程）",
            "python -X utf8 scripts/parallel_fetch.py --limit 10          # 冒烟",
            "python -X utf8 scripts/parallel_fetch.py                     # 三路各抓到底后自动合并进主库拷贝",
            "python -X utf8 scripts/parallel_fetch.py --lanes 1           # 退化成单路",
            "python -X utf8 scripts/parallel_fetch.py --on-429 abort      # 任一路撞限流就全停",
            "",
            "# 单路手工跑，写自己的库副本，不碰主库",
            "python -X utf8 scripts/shard_worker.py --shard data/shards/shard-01.txt --db _work/db/shard-01.db",
            "",
            "# 全部抓完后，由唯一写库者逐份合并进主库",
            "python -X utf8 scripts/merge_shard.py --shard-db _work/db/shard-01.db",
            "```",
            "",
            "纪律：抓取端不提交 git、不写真主库；`_work/db/*.blocked` 存在时该 shard 必须停手（见 §7.3 限流）。",
            "",
        ]
        with open(readme, "w", encoding="utf-8", newline="\n") as f:
            f.write("\n".join(lines))
        print(f"[write] {readme}")

    for s in shards:
        print(f"shard-{s['index']:02d}: {len(s['words'])} 词  "
              f"{s['file_range'][0] or '-'} … {s['file_range'][1] or '-'}"
              f"（所属字母段 {s['range'][0] or '-'} … {s['range'][1] or '-'}，段内 {s['segment']} 词）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
