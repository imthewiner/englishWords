"""分片抓取工人：每个 shard 只写自己的库副本，绝不碰主库。

用法：
  python -X utf8 scripts/shard_worker.py --shard data/shards/shard-01.txt --db _work/db/shard-01.db
  python -X utf8 scripts/shard_worker.py --shard data/shards/shard-01.txt --db _work/db/shard-01.db --limit 20

设计（对应 docs/AI-词源扩充标准.md §5 / §7.3）：
- 抓取可并行、写库必须串行：本脚本只写 --db 指定的副本；
  首次运行用 sqlite3 backup API 从主库取一份一致快照，之后复用。
- 断点续跑：副本 research 表里已有的词直接跳过，可随时 Ctrl-C 再起。
- 词间隔默认 0.8 秒（--interval），UA 用项目既有 wiki.UA，不换 UA、不换代理。
- 429 处理（实测见 _work/shard-01-smoke*.log）：Wikimedia 走 envoy 限流，
  Retry-After: 1，约 10–13 次请求后撞墙，40–45 秒后恢复。
  默认 --on-429 backoff：按 §7.3 等 --block-wait 秒后重抓同一个词，连续撞墙
  超过 --max-blocks 次才写 <db>.blocked 并退出（退出码 2）。
  要严格「一见 429 就停」，加 --on-429 abort。
- 403 一律立即停：写 <db>.blocked，退出码 2（403 是 UA/IP 被封，重试无意义）。
- 不修改 research.py / wiki.py 等现有文件；只在运行时打两个补丁：
  research.DB_PATH 指向副本、wiki._http_get 换成不吞 429/403 的实现。
- _work/cache 三路共用：同页只抓一次，三路一起省配额。
"""
from __future__ import annotations

import argparse
import gzip
import json
import os
import sqlite3
import sys
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import research  # noqa: E402
import wiki  # noqa: E402

MAIN_DB = os.path.join(ROOT, "data", "db", "etymology.db")


class Blocked(BaseException):
    """限流信号。继承 BaseException，避开 research/wiki 里的 except Exception 吞掉。"""

    def __init__(self, code: int, url: str):
        super().__init__(f"HTTP {code} {url}")
        self.code = code
        self.url = url


def _http_get_strict(url: str, retries: int = 3) -> bytes:
    """与 wiki._http_get 同形，但 429/403 立刻抛出，不做退避重试。"""
    delay = 2.0
    for attempt in range(retries):
        try:
            req = urllib.request.Request(
                url, headers={"User-Agent": wiki.UA, "Accept-Encoding": "gzip"}
            )
            with urllib.request.urlopen(req, timeout=40) as resp:
                raw = resp.read()
                if resp.headers.get("Content-Encoding") == "gzip":
                    raw = gzip.decompress(raw)
                return raw
        except urllib.error.HTTPError as e:
            if e.code in (429, 403):
                raise Blocked(e.code, url) from e
            if e.code in (500, 502, 503) and attempt < retries - 1:
                time.sleep(delay)
                delay *= 2
                continue
            raise
        except Blocked:
            raise
        except Exception:
            if attempt < retries - 1:
                time.sleep(delay)
                delay *= 2
                continue
            raise
    raise RuntimeError("unreachable")


def snapshot_db(src: str, dst: str) -> bool:
    """从主库取一份一致快照。返回 True 表示本次新建。"""
    if os.path.exists(dst):
        return False
    os.makedirs(os.path.dirname(os.path.abspath(dst)), exist_ok=True)
    tmp = dst + ".tmp"
    if os.path.exists(tmp):
        os.remove(tmp)
    source = sqlite3.connect(src, timeout=30)
    target = sqlite3.connect(tmp)
    try:
        source.backup(target)
    finally:
        target.close()
        source.close()
    os.replace(tmp, dst)
    return True


def load_words(path: str) -> list[str]:
    out: list[str] = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            w = research.normalize(line)
            if not w or " " in w:
                continue
            if not w.replace("'", "").replace("-", "").isalpha():
                continue
            out.append(w)
    return list(dict.fromkeys(out))


def done_words(con: sqlite3.Connection) -> set[str]:
    seen = {r[0] for r in con.execute("select word from research")}
    seen |= {r[0] for r in con.execute("select word from words")}
    return seen


def blocked_path(db_path: str) -> str:
    return os.path.splitext(db_path)[0] + ".blocked"


def stamp() -> str:
    """日志时间戳：三路并行时靠它证明进程交错。"""
    return time.strftime("%H:%M:%S")


def write_blocked(db_path: str, code: int, word: str, url: str, done: int, detail: dict) -> str:
    path = blocked_path(db_path)
    payload = {
        "reason": f"HTTP {code}",
        "code": code,
        "word": word,
        "url": url[:300],
        "done_before_block": done,
        "at": research.now(),
        "detail": detail,
        "action": "停抓：确认限流解除后删掉本文件再续跑（副本已存进度，不会重抓）",
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    return path


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    ap = argparse.ArgumentParser(description="分片抓取：写自己的库副本")
    ap.add_argument("--shard", required=True, help="分片词表，每行一个词")
    ap.add_argument("--db", required=True, help="本 shard 的库副本路径，例如 _work/db/shard-01.db")
    ap.add_argument("--limit", type=int, default=0, help="本次最多抓多少个词（0 = 不限）")
    ap.add_argument("--interval", type=float, default=0.8, help="词间隔秒数，默认 0.8")
    ap.add_argument("--source-db", default=MAIN_DB, help="首次快照的来源库，默认主库")
    ap.add_argument("--ai", action="store_true", help="启用 AI 中文摘要（默认关闭，需要 ETYMOLOGY_AI_KEY）")
    ap.add_argument("--ignore-blocked", action="store_true", help="忽略已存在的 .blocked 标记强行开抓")
    ap.add_argument("--on-429", choices=("backoff", "abort"), default="backoff",
                    help="429 处理：backoff=等待后重抓（默认）；abort=立即写 .blocked 退出")
    ap.add_argument("--block-wait", type=float, default=45.0, help="429 后退避秒数，按次数递增，上限 120")
    ap.add_argument("--retry", type=int, default=2, help="同一单词遇 429 的最多重试次数")
    ap.add_argument("--max-blocks", type=int, default=40, help="整轮累计撞墙次数上限，超过即写 .blocked 退出")
    args = ap.parse_args()

    shard = os.path.abspath(args.shard)
    db_path = os.path.abspath(args.db)
    if not os.path.exists(shard):
        print(f"shard 不存在: {shard}", file=sys.stderr)
        return 2
    if os.path.abspath(args.source_db) == db_path:
        print("--db 不能指向主库，必须用副本", file=sys.stderr)
        return 2

    mark = blocked_path(db_path)
    if os.path.exists(mark) and not args.ignore_blocked:
        print(f"已存在限流标记 {mark}，先确认限流解除再删除它（或用 --ignore-blocked）", file=sys.stderr)
        return 2

    created = snapshot_db(os.path.abspath(args.source_db), db_path)
    print(f"{stamp()} [init] 副本 {db_path} {'已新建' if created else '复用'}")

    research.DB_PATH = db_path
    wiki._http_get = _http_get_strict

    words = load_words(shard)
    con = research.connect()
    try:
        seen = done_words(con)
        pending = [w for w in words if w not in seen]
        todo = pending[: args.limit] if args.limit > 0 else pending
        print(
            f"{stamp()} [plan] shard={os.path.basename(shard)} 词表 {len(words)} 词，"
            f"副本已有 {len(words) - len(pending)}，本次待抓 {len(todo)}"
        )

        ok = no_source = fail = 0
        blocks = 0
        waited = 0.0
        started = time.time()
        abort: tuple[int, str, str] | None = None
        last_word = ""

        for i, w in enumerate(todo, 1):
            last_word = w
            t0 = time.time()
            tries = 0
            while True:
                try:
                    rec = research.research_word(w, use_ai=args.ai, con=con)
                    if not rec.get("in_db"):
                        research.save_research(rec, con=con)
                        status = rec.get("status", "draft")
                    else:
                        status = "in_db"
                    err = str(rec.get("error") or "")
                    if err and ("429" in err or "403" in err):
                        raise Blocked(429 if "429" in err else 403, rec.get("source_url", ""))
                    break
                except Blocked as b:
                    blocks += 1
                    if b.code == 403 or args.on_429 == "abort" or tries >= args.retry:
                        abort = (b.code, w, str(b.url))
                        break
                    if blocks > args.max_blocks:
                        abort = (b.code, w, str(b.url))
                        break
                    tries += 1
                    wait = min(args.block_wait * tries, 120.0)
                    print(f"{stamp()} [{i}/{len(todo)}] {w}  429 退避 {wait:.0f}s（第 {blocks} 次撞墙）",
                          file=sys.stderr, flush=True)
                    time.sleep(wait)
                    waited += wait
                except Exception as e:  # 单词语法/网络异常不拖垮整批
                    fail += 1
                    print(f"{stamp()} [{i}/{len(todo)}] {w}  ERROR {type(e).__name__}: {e}",
                          file=sys.stderr, flush=True)
                    break

            if abort is not None:
                print(f"{stamp()} [{i}/{len(todo)}] {w}  BLOCKED {abort[0]}", file=sys.stderr, flush=True)
                break

            if status == "no_source":
                no_source += 1
            else:
                ok += 1
            print(
                f"{stamp()} [{i}/{len(todo)}] {w}  {status}  conf={rec.get('confidence') or '-'}  "
                f"{time.time() - t0:.1f}s",
                flush=True,
            )
            if i < len(todo):
                time.sleep(max(0.0, args.interval))

        elapsed = time.time() - started
        summary = {
            "shard": os.path.basename(shard),
            "db": db_path,
            "planned": len(todo),
            "ok": ok,
            "no_source": no_source,
            "failed": fail,
            "blocks_429": blocks,
            "waited_s": round(waited, 1),
            "elapsed_s": round(elapsed, 1),
            "per_word_s": round(elapsed / max(len(todo), 1), 2),
            "aborted": None if abort is None else {"code": abort[0], "word": abort[1]},
            "at": research.now(),
        }

        con.execute(
            "INSERT INTO admin_log(action,target,detail,created_at) VALUES(?,?,?,?)",
            ("shard_run", os.path.basename(shard), json.dumps(summary, ensure_ascii=False), research.now()),
        )
        con.commit()

        if abort is not None:
            path = write_blocked(db_path, abort[0], abort[1], abort[2], ok + no_source, summary)
            print(f"[blocked] 限流 {abort[0]}，已写 {path}，停止本 shard", file=sys.stderr)
            print("SHARD_SUMMARY " + json.dumps(summary, ensure_ascii=False))
            return 2

        print(
            f"[done] 抓取 {len(todo)} 词：有来源 {ok}、无来源 {no_source}、失败 {fail}，"
            f"429 撞墙 {blocks} 次、退避共 {waited:.0f}s，总耗时 {elapsed:.1f}s"
            f"（{summary['per_word_s']}s/词）"
        )
        print("SHARD_SUMMARY " + json.dumps(summary, ensure_ascii=False))
        return 0 if fail == 0 else 1
    finally:
        con.close()


if __name__ == "__main__":
    raise SystemExit(main())
