"""在线补抓仍缺释义的单词（有道词典 jsonapi），供 ECDICT 未命中的少量尾巴使用。

用法：
  python scripts/fetch_gloss_online.py              # 只抓并报告，不写库
  python scripts/fetch_gloss_online.py --apply      # 写回 words.gloss_zh
  python scripts/fetch_gloss_online.py --limit 10   # 先试抓 10 条
  python scripts/fetch_gloss_online.py --weak       # 改写「X 的变体 / = xxx」这类弱释义
  python scripts/fetch_gloss_online.py --weak --apply

背景：ECDICT 覆盖 30,565 / 30,650 条缺释义词，剩几十条是英式拼写、罕见派生词、
WordNet 连字符复合词，离线词库没有。这里按词逐个查有道词典，
取 ec（英汉词典）释义，没有 ec 才退化到 web_trans，
结果缓存到 data/sources/youdao_gloss_cache.jsonl，重跑不重复请求。

--weak 模式只挑 is_weak() 判定的不可用释义（无中文、只是「bed 的变体」、
「<主英>= canonize」别名），改写后仍弱的不写回。
仍抓不到的留给 scripts/derive_gloss.py 别名解析或构词拼义。
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from backfill_gloss import clean_translation, is_weak  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(ROOT, "data", "db", "etymology.db")
CACHE = os.path.join(ROOT, "data", "sources", "youdao_gloss_cache.jsonl")
REPORT = os.path.join(ROOT, "data", "reports", "gloss_online.json")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36"
TAG = re.compile(r"<[^>]{1,40}>")


def load_cache() -> dict[str, dict]:
    cache: dict[str, dict] = {}
    if os.path.exists(CACHE):
        with open(CACHE, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                cache[rec["word"]] = rec
    return cache


def query(word: str, timeout: int = 20) -> dict:
    url = "https://dict.youdao.com/jsonapi?q=" + urllib.parse.quote(word)
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Referer": "https://dict.youdao.com/"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


def parse(data: dict) -> tuple[str, str]:
    """返回 (释义, 来源字段)。优先英汉词典 ec，其次网络释义 web_trans。"""
    ec = data.get("ec") or {}
    entries = ec.get("word") or []
    if isinstance(entries, dict):
        entries = [entries]
    lines: list[str] = []
    for entry in entries:
        for trs in entry.get("trs") or []:
            for tr in trs.get("tr") or []:
                val = (tr.get("l") or {}).get("i")
                if isinstance(val, list):
                    lines.extend(str(x) for x in val)
                elif isinstance(val, str):
                    lines.append(val)
    if lines:
        gloss = clean_translation("\n".join(lines))
        if gloss:
            return gloss, "youdao-ec"

    web = data.get("web_trans") or {}
    values: list[str] = []
    for item in web.get("web-translation") or []:
        for tr in item.get("trans") or []:
            val = TAG.sub("", str(tr.get("value") or "")).strip()
            if val and val not in values:
                values.append(val)
    if values:
        # 网络释义常常是半句话，取前两条拼起来，交给统一清洗去掉标点噪声
        return clean_translation("\n".join(values[:2])), "youdao-web"
    return "", ""


def main() -> None:
    apply = "--apply" in sys.argv
    limit = 0
    if "--limit" in sys.argv:
        limit = int(sys.argv[sys.argv.index("--limit") + 1])

    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    weak_mode = "--weak" in sys.argv
    if weak_mode:
        # 已有释义但不可用（无中文、只是「X 的变体/过去式」这类交叉引用）
        pool = con.execute(
            "select id, word, gloss_zh from words where gloss_zh is not null and trim(gloss_zh) <> '' order by id"
        ).fetchall()
        targets = [r for r in pool if is_weak(r["gloss_zh"])]
    else:
        targets = con.execute(
            "select id, word, gloss_zh from words where gloss_zh is null or trim(gloss_zh) = '' order by id"
        ).fetchall()
    if limit:
        targets = targets[:limit]
    print(f"{'待改写弱释义' if weak_mode else '待补抓'} {len(targets):,} 条")

    cache = load_cache()
    os.makedirs(os.path.dirname(CACHE), exist_ok=True)
    cache_fh = open(CACHE, "a", encoding="utf-8")
    updates: list[tuple[str, int, str]] = []
    failed: list[str] = []
    hits = {"youdao-ec": 0, "youdao-web": 0}
    samples: list[dict] = []

    for row in targets:
        word = row["word"]
        rec = cache.get(word)
        if rec is None:
            try:
                data = query(word)
                gloss, mode = parse(data)
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
                rec = {"word": word, "gloss": "", "mode": "", "error": str(exc)[:200]}
                cache[word] = rec
                cache_fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
                cache_fh.flush()
                failed.append(word)
                continue
            rec = {"word": word, "gloss": gloss, "mode": mode}
            cache[word] = rec
            cache_fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            cache_fh.flush()
            time.sleep(0.25)
        gloss, mode = rec.get("gloss") or "", rec.get("mode") or ""
        if gloss:
            gloss = clean_translation(gloss)  # 缓存可能来自旧版清洗规则，重洗一遍
        if not gloss or is_weak(gloss):
            failed.append(word)
            continue
        hits[mode] = hits.get(mode, 0) + 1
        updates.append((gloss, row["id"], mode))
        if len(samples) < 25:
            samples.append({"word": word, "mode": mode, "gloss": gloss})

    print(f"有道命中 {len(updates):,} 条（ec {hits.get('youdao-ec', 0):,}，web {hits.get('youdao-web', 0):,}），"
          f"未命中 {len(failed):,} 条")
    for s in samples:
        print(f"  {s['word']:<18} [{s['mode']}] {s['gloss']}")

    report = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "source": "有道词典 jsonapi",
        "mode": "weak" if weak_mode else "empty",
        "checked": len(targets),
        "matched": len(updates),
        "hit_ec": hits.get("youdao-ec", 0),
        "hit_web": hits.get("youdao-web", 0),
        "failed": failed,
        "samples": samples,
        "applied": apply,
    }
    os.makedirs(os.path.dirname(REPORT), exist_ok=True)
    report_path = REPORT if not weak_mode else REPORT.replace(".json", "_weak.json")
    with open(report_path, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    if not apply:
        con.close()
        cache_fh.close()
        print(f"这是 dry-run；报告已写入 {os.path.relpath(report_path, ROOT)}，确认后加 --apply 写回。")
        return

    now = time.strftime("%Y-%m-%dT%H:%M:%S")
    if weak_mode:
        con.executemany(
            "update words set gloss_zh=?, updated_at=? where id=?",
            [(gloss, now, wid) for gloss, wid, _mode in updates],
        )
    else:
        con.executemany(
            "update words set gloss_zh=?, updated_at=? where id=? and (gloss_zh is null or trim(gloss_zh)='')",
            [(gloss, now, wid) for gloss, wid, _mode in updates],
        )
    con.executemany(
        "insert into admin_log(action, target, detail, created_at) values('gloss_backfill', ?, ?, ?)",
        [(str(wid), f"youdao:{mode}", now) for _gloss, wid, mode in updates],
    )
    con.commit()
    left = con.execute(
        "select count(*) from words where gloss_zh is null or trim(gloss_zh) = ''"
    ).fetchone()[0]
    con.close()
    cache_fh.close()
    print(f"已写回 {len(updates):,} 条，剩余无释义 {left:,} 条")


if __name__ == "__main__":
    main()
