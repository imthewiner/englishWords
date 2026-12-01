"""并行抓取入口：一条 run 里用 subprocess 同时拉起 N 个 shard_worker.py。

为什么不是多 agent：本项目是 in_place 执行模式，平台对同一个本地目录一次只允许
一条 agent run，多个 agent 挂在同一目录上会互相排队（waiting_local_directory）。
目录锁管的是 agent run，不管 run 内部的子进程——所以并行必须落在一个 run 里，
用系统进程实现。

用法：
  python -X utf8 scripts/parallel_fetch.py --limit 10
  python -X utf8 scripts/parallel_fetch.py                     # 三路各抓到底
  python -X utf8 scripts/parallel_fetch.py --lanes 1           # 退化成单路
  python -X utf8 scripts/parallel_fetch.py --on-429 abort      # 任一路撞限流就全停
  python -X utf8 scripts/parallel_fetch.py --no-merge          # 只抓不合

行为：
- 每路一个进程、一个库副本（_work/db/shard-0N.db）、一个日志（_work/par-shard-0N.log）。
- 任一路写出 <db>.blocked，立刻 terminate 其余各路，整体退出码 2。
- 全部结束后按路打印：成功 / 无来源 / 失败 / 429 次数 / 退避秒数 / 耗时 / 是否中断。
- 默认再调 merge_shard.py 合并进主库拷贝（_work/db/merge-test.db），不碰真主库；
  要写真主库必须显式 --merge-target data/db/etymology.db --allow-main-write。
- 日志行首带时间戳，交错即为「多进程确实同时在跑」的证据，--timeline N 会打印前 N 行。
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import sqlite3
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHARD_DIR = os.path.join(ROOT, "data", "shards")
DB_DIR = os.path.join(ROOT, "_work", "db")
MAIN_DB = os.path.join(ROOT, "data", "db", "etymology.db")
WORKER = os.path.join(ROOT, "scripts", "shard_worker.py")
MERGER = os.path.join(ROOT, "scripts", "merge_shard.py")

LINE_RE = re.compile(r"^(\d\d:\d\d:\d\d) \[\d+/\d+\]")


def stamp() -> str:
    return time.strftime("%H:%M:%S")


def snapshot(src: str, dst: str) -> None:
    if os.path.exists(dst):
        os.remove(dst)
    os.makedirs(os.path.dirname(os.path.abspath(dst)), exist_ok=True)
    s = sqlite3.connect(src, timeout=30)
    d = sqlite3.connect(dst)
    try:
        s.backup(d)
    finally:
        d.close()
        s.close()


def blocked_path(db: str) -> str:
    return os.path.splitext(db)[0] + ".blocked"


def read_summary(log: str) -> dict | None:
    if not os.path.exists(log):
        return None
    last = None
    with open(log, encoding="utf-8", errors="replace") as f:
        for line in f:
            if "SHARD_SUMMARY " in line:
                last = line.split("SHARD_SUMMARY ", 1)[1].strip()
    if not last:
        return None
    try:
        return json.loads(last)
    except json.JSONDecodeError:
        return None


def read_timeline(log: str, limit: int) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    if not os.path.exists(log):
        return out
    with open(log, encoding="utf-8", errors="replace") as f:
        for line in f:
            m = LINE_RE.match(line)
            if m:
                out.append((m.group(1), line.strip()))
                if len(out) >= limit:
                    break
    return out


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    ap = argparse.ArgumentParser(description="一条 run 内并行跑 N 个 shard_worker 子进程")
    ap.add_argument("--shards", nargs="*", help="分片文件；缺省取 data/shards/shard-*.txt")
    ap.add_argument("--db-dir", default=DB_DIR)
    ap.add_argument("--lanes", type=int, default=0, help="最多跑几路（0 = 分片数）")
    ap.add_argument("--limit", type=int, default=0, help="每路最多抓多少词（0 = 不限）")
    ap.add_argument("--interval", type=float, default=0.8, help="每路词间隔，默认 0.8")
    ap.add_argument("--on-429", choices=("abort", "backoff"), default="backoff",
                    help="429 处理：abort=立即写 .blocked 全停；backoff=退避重抓（默认）")
    ap.add_argument("--block-wait", type=float, default=45.0, help="透传给 shard_worker")
    ap.add_argument("--retry", type=int, default=2, help="同一单词遇 429 的最多重试次数，透传")
    ap.add_argument("--max-blocks", type=int, default=40, help="单路累计撞墙上限，透传")
    ap.add_argument("--clear-blocked", action="store_true", help="开跑前删掉陈旧的 .blocked 标记")
    ap.add_argument("--timeout", type=int, default=0, help="整体超时秒数，0 = 不限")
    ap.add_argument("--timeline", type=int, default=8, help="每路打印前 N 条带时间戳的日志（0 = 不打）")
    ap.add_argument("--no-merge", action="store_true", help="抓完不合并")
    ap.add_argument("--merge-target", default=os.path.join(ROOT, "_work", "db", "merge-test.db"),
                    help="合并目标库，默认主库拷贝")
    ap.add_argument("--allow-main-write", action="store_true", help="允许 --merge-target 指向真主库")
    args = ap.parse_args()

    shards = args.shards or sorted(glob.glob(os.path.join(SHARD_DIR, "shard-*.txt")))
    if not shards:
        print(f"没找到分片：{SHARD_DIR}/shard-*.txt，先跑 scripts/make_shards.py", file=sys.stderr)
        return 2
    if args.lanes and args.lanes > 0:
        shards = shards[: args.lanes]

    target = os.path.abspath(args.merge_target)
    if target == os.path.abspath(MAIN_DB) and not args.allow_main_write:
        print("拒绝写主库：--merge-target 指向真主库，需要 --allow-main-write 明确授权", file=sys.stderr)
        return 2

    os.makedirs(args.db_dir, exist_ok=True)
    lanes = []
    for shard in shards:
        stem = os.path.splitext(os.path.basename(shard))[0]
        db = os.path.join(args.db_dir, stem + ".db")
        log = os.path.join(ROOT, "_work", f"par-{stem}.log")
        if args.clear_blocked:
            for p in (blocked_path(db),):
                if os.path.exists(p):
                    os.remove(p)
                    print(f"{stamp()} [clear] 删掉陈旧标记 {p}")
        lanes.append({"shard": os.path.abspath(shard), "stem": stem, "db": os.path.abspath(db), "log": log})

    print(f"{stamp()} [start] {len(lanes)} 路并行，每路 --limit {args.limit or '不限'}，"
          f"间隔 {args.interval}s，429 策略 {args.on_429}")

    procs = []
    for lane in lanes:
        cmd = [
            sys.executable, "-X", "utf8", WORKER,
            "--shard", lane["shard"],
            "--db", lane["db"],
            "--interval", str(args.interval),
            "--on-429", args.on_429,
            "--block-wait", str(args.block_wait),
            "--retry", str(args.retry),
            "--max-blocks", str(args.max_blocks),
        ]
        if args.limit:
            cmd += ["--limit", str(args.limit)]
        fh = open(lane["log"], "w", encoding="utf-8")
        proc = subprocess.Popen(cmd, stdout=fh, stderr=subprocess.STDOUT, cwd=ROOT)
        lane["fh"] = fh
        lane["pid"] = proc.pid
        lane["terminated"] = False
        procs.append((proc, lane))
        print(f"{stamp()} [spawn] lane={lane['stem']} pid={proc.pid} db={lane['db']}")

    t0 = time.time()
    blocked_by = None
    timed_out = False
    while any(p.poll() is None for p, _ in procs):
        hit = [ln for p, ln in procs if os.path.exists(blocked_path(ln["db"]))]
        if hit:
            blocked_by = hit[0]["stem"]
            print(f"{stamp()} [blocked] lane={blocked_by} 写出 .blocked，终止其余各路")
            for p, ln in procs:
                if p.poll() is None and ln["stem"] != blocked_by:
                    ln["terminated"] = True
                    p.terminate()
            break
        if args.timeout and time.time() - t0 > args.timeout:
            timed_out = True
            print(f"{stamp()} [timeout] 超过 {args.timeout}s，终止全部")
            for p, ln in procs:
                if p.poll() is None:
                    ln["terminated"] = True
                    p.terminate()
            break
        time.sleep(0.5)

    for p, ln in procs:
        try:
            p.wait(timeout=15)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()
        ln["fh"].close()
        ln["exit"] = p.returncode
        ln["blocked"] = os.path.exists(blocked_path(ln["db"]))
        ln["summary"] = read_summary(ln["log"])

    wall = time.time() - t0

    print(f"\n{stamp()} [result] 总耗时 {wall:.1f}s")
    print(f"{'lane':10s} {'exit':>4s} {'成功':>5s} {'无来源':>6s} {'失败':>5s} {'429':>4s} {'退避s':>6s} {'耗时s':>7s} 状态")
    tot_ok = tot_ns = tot_fail = tot_429 = 0
    for ln in lanes:
        s = ln["summary"] or {}
        ok = int(s.get("ok", 0))
        ns = int(s.get("no_source", 0))
        fa = int(s.get("failed", 0))
        b4 = int(s.get("blocks_429", 0))
        tot_ok += ok
        tot_ns += ns
        tot_fail += fa
        tot_429 += b4
        state = "被终止" if ln["terminated"] else ("blocked" if ln["blocked"] else "完成")
        print(f"{ln['stem']:10s} {ln['exit']:>4d} {ok:>5d} {ns:>6d} {fa:>5d} {b4:>4d} "
              f"{s.get('waited_s', 0):>6} {s.get('elapsed_s', 0):>7} {state}")
    print(f"{'合计':10s} {'':>4s} {tot_ok:>5d} {tot_ns:>6d} {tot_fail:>5d} {tot_429:>4d}")

    if args.timeline:
        print(f"\n[timeline] 每路前 {args.timeline} 条（时间戳交错 = 多进程同时在跑）")
        merged: list[tuple[str, str, str]] = []
        for ln in lanes:
            for ts, line in read_timeline(ln["log"], args.timeline):
                merged.append((ts, ln["stem"], line))
        for ts, stem, line in sorted(merged):
            print(f"  {line}")

    merge_result = None
    if not args.no_merge and not blocked_by and not timed_out:
        print(f"\n{stamp()} [merge] 先做一份目标库快照 {target}")
        snapshot(MAIN_DB, target)
        merge_result = {"target": target, "lanes": [], "inserted": 0, "skipped": 0}
        for ln in lanes:
            r = subprocess.run(
                [sys.executable, "-X", "utf8", MERGER, "--shard-db", ln["db"], "--main-db", target],
                capture_output=True, cwd=ROOT,
            )
            out = r.stdout.decode("utf-8", "replace")
            summary = None
            for line in out.splitlines():
                if "MERGE_SUMMARY " in line:
                    summary = json.loads(line.split("MERGE_SUMMARY ", 1)[1])
            if summary:
                merge_result["inserted"] += summary["inserted"]
                merge_result["skipped"] += summary["skipped"]
                merge_result["lanes"].append({"lane": ln["stem"], **{
                    k: summary[k] for k in ("research_before", "research_after", "inserted", "skipped")
                }})
                print(f"  {ln['stem']}: 新增 {summary['inserted']}，跳过 {summary['skipped']}，"
                      f"目标库 {summary['research_before']} → {summary['research_after']}")
            else:
                print(f"  {ln['stem']}: 合并失败 rc={r.returncode} {r.stderr.decode('utf-8', 'replace')[:200]}",
                      file=sys.stderr)
        c = sqlite3.connect(target, timeout=20)
        merge_result["target_research"] = c.execute("select count(*) from research").fetchone()[0]
        c.close()
        print(f"  {stamp()} 目标库最终 research = {merge_result['target_research']}")

    payload = {
        "lanes": [{"lane": ln["stem"], "pid": ln["pid"], "exit": ln["exit"],
                   "blocked": ln["blocked"], "summary": ln["summary"]} for ln in lanes],
        "wall_s": round(wall, 1),
        "totals": {"ok": tot_ok, "no_source": tot_ns, "failed": tot_fail, "blocks_429": tot_429},
        "blocked_by": blocked_by,
        "timed_out": timed_out,
        "merge": merge_result,
    }
    print("PARALLEL_SUMMARY " + json.dumps(payload, ensure_ascii=False))

    if blocked_by or timed_out:
        return 2
    return 0 if all(ln["exit"] == 0 for ln in lanes) else 1


if __name__ == "__main__":
    raise SystemExit(main())
