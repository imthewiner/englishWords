"""分片抓取：只抓 Wiktionary 原文，写自己的 jsonl，全程不连数据库。

设计依据（维护者 2026-12-01 授权 + 当日实测）：
  - 抓取与写库分离：抓取端零 DB 访问，避免 SQLite 单写者冲突；
  - 断点续跑：jsonl 里已有的词直接跳过；
  - 词间隔 0.8 秒，项目 UA；
  - 429/403：默认 backoff（Wikimedia envoy 按出口 IP 计数配额，实测 10–13 次即撞墙、
    Retry-After 1 秒、约 40–45 秒后恢复，所以"一撞就退"等于每次只能抓十来个词）；
    需要严格"一撞即停"时用 --on-429 abort，会写 <out>.blocked 并以退出码 2 结束。

切分（segment / root 匹配）需要 entries 词素目录，属于写库侧的能力，放在
import_shard.py 里做；本脚本只负责把原文抓回来。

用法：
  python scripts/fetch_shard.py --shard data/shards/shard-01.txt --out data/research/shard-01.jsonl --limit 50
  python scripts/fetch_shard.py --shard data/shards/shard-01.txt --out data/research/shard-01.jsonl
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import research  # noqa: E402
import wiki  # noqa: E402

BLOCK_MARK = "You are making too many requests"
USER_AGENT = research.UA


class Blocked(Exception):
    """429 / 403：配额撞墙，不能当普通异常吞掉。"""


def http_get(url: str, timeout: int = 30) -> str:
    import urllib.error
    import urllib.request

    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        if e.code in (429, 403):
            raise Blocked(f"HTTP {e.code}") from e
        raise
    except Exception as e:
        body = str(e)
        if BLOCK_MARK in body:
            raise Blocked(body[:120]) from e
        raise


def install_block_hook() -> None:
    """把 wiki 模块的 HTTP 出口换成会抛 Blocked 的版本（只影响本进程）。"""
    wiki._http_get = http_get  # type: ignore[attr-defined]


def load_done(out_path: str) -> set[str]:
    done: set[str] = set()
    if not os.path.exists(out_path):
        return done
    with open(out_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                done.add(json.loads(line)["word"])
            except Exception:
                continue
    return done


def load_shard(path: str) -> list[str]:
    with open(path, "r", encoding="utf-8") as f:
        return [l.strip() for l in f if l.strip()]


def fetch_one(word: str) -> dict:
    """抓一个词的原文；不连库、不切分。"""
    fetched = research.fetch_etymology(word)
    text = (fetched.get("text") or "").strip()
    now = datetime.now().strftime("%Y-%m-%d")
    if not text:
        return {
            "word": word,
            "status": "no_source",
            "etymology_en": "",
            "source_site": research.WIKT,
            "source_page": fetched.get("page") or word,
            "source_url": "",
            "source_tier": "community",
            "source_label": "Wiktionary · 词源（未找到章节）",
            "retrieved_at": now,
            "note": "Wiktionary 未提供该词的 Etymology 章节，未做任何推断。",
            "error": (fetched.get("error") or "")[:200],
        }
    return {
        "word": word,
        "status": "draft",
        "etymology_en": text[:2000],
        "source_site": research.WIKT,
        "source_page": fetched.get("page") or word,
        "source_url": fetched.get("url") or "",
        "source_tier": "community",
        "source_label": "Wiktionary · 英语词源",
        "retrieved_at": now,
        "note": "分片抓取（未配置 AI，仅存原文）。",
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="分片抓取 → jsonl（不连库）")
    ap.add_argument("--shard", required=True, help="词表文件，每行一个词")
    ap.add_argument("--out", required=True, help="输出 jsonl，例如 data/research/shard-01.jsonl")
    ap.add_argument("--limit", type=int, default=0, help="本次最多抓多少个词（0 = 不限）")
    ap.add_argument("--interval", type=float, default=0.8, help="词间隔秒数")
    ap.add_argument("--on-429", choices=["backoff", "abort"], default="backoff")
    ap.add_argument("--block-wait", type=float, default=45.0, help="撞墙后等待秒数（每次递增，上限 120）")
    ap.add_argument("--max-blocks", type=int, default=8, help="累计撞墙多少次后放弃")
    args = ap.parse_args()

    install_block_hook()
    words = load_shard(args.shard)
    done = load_done(args.out)
    todo = [w for w in words if w not in done]
    if args.limit:
        todo = todo[: args.limit]
    if not todo:
        print(json.dumps({"shard": args.shard, "todo": 0, "note": "分片已抓完"}, ensure_ascii=False))
        return 0

    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    blocked_mark = args.out + ".blocked"
    ok = no_source = fail = blocks = 0
    started = time.time()
    with open(args.out, "a", encoding="utf-8", newline="\n") as f:
        for i, word in enumerate(todo, 1):
            try:
                rec = fetch_one(word)
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                f.flush()
                if rec["status"] == "no_source":
                    no_source += 1
                else:
                    ok += 1
            except Blocked as e:
                blocks += 1
                with open(blocked_mark, "a", encoding="utf-8") as bf:
                    bf.write(json.dumps({"at": datetime.now().isoformat(timespec="seconds"), "word": word, "err": str(e)}, ensure_ascii=False) + "\n")
                if args.on_429 == "abort" or blocks >= args.max_blocks:
                    print(json.dumps({"stopped": "blocked", "blocks": blocks, "done": ok + no_source, "err": str(e)}, ensure_ascii=False))
                    return 2
                wait = min(args.block_wait * blocks, 120)
                print(json.dumps({"block": blocks, "wait_s": wait, "at": word}, ensure_ascii=False), flush=True)
                time.sleep(wait)
                continue
            except Exception as e:
                fail += 1
                f.write(json.dumps({"word": word, "status": "error", "error": str(e)[:200], "retrieved_at": datetime.now().strftime("%Y-%m-%d")}, ensure_ascii=False) + "\n")
                f.flush()
            if i < len(todo):
                time.sleep(args.interval)
            if i % 25 == 0:
                print(json.dumps({"progress": i, "of": len(todo), "ok": ok, "no_source": no_source, "fail": fail, "blocks": blocks}, ensure_ascii=False), flush=True)

    elapsed = int(time.time() - started)
    summary = {
        "shard": os.path.basename(args.shard),
        "out": os.path.relpath(args.out, ROOT).replace("\\", "/"),
        "fetched": ok + no_source,
        "with_source": ok,
        "no_source": no_source,
        "failed": fail,
        "blocks": blocks,
        "elapsed_s": elapsed,
        "words_per_min": round((ok + no_source) / max(elapsed / 60.0, 0.01), 1),
    }
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
