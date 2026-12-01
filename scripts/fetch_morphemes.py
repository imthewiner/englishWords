"""词素直抓线：从 Wiktionary 词素分类取候选，抓词素页自身的 Etymology 原文，写成提案。

依据（维护者 2026-12-01 授权）：「补根走词素直抓线，放弃从单词词源反推」。
候选来自 Wiktionary 分类，不是模型记忆：
  Category:English prefixes / suffixes / combining forms
  Category:Latin prefixes / suffixes
每条候选只做两件事：抓页面原文、按第 9 节模板写提案。是否入档由 review_proposals.py 判。

用法：
  python scripts/fetch_morphemes.py --limit 200 --suffix-limit 20
  python scripts/fetch_morphemes.py --limit 60 --dry-run     # 只看候选，不写文件
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
import time
import unicodedata
import urllib.parse
import urllib.request
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import research  # noqa: E402
import wiki  # noqa: E402
from mine_roots import LANGS, LANG_RE  # noqa: E402

DB = os.path.join(ROOT, "data", "db", "etymology.db")
PROPOSAL_DIR = os.path.join(ROOT, "data", "proposals", "morphemes")
API = "https://en.wiktionary.org/w/api.php"
UA = {"User-Agent": "EtymologyKB/1.0 (educational research; contact: local)"}

CATS = {
    "root": [
        "Category:English combining forms",
        "Category:Latin roots",
        "Category:Ancient Greek roots",
    ],
    "prefix": ["Category:English prefixes", "Category:Latin prefixes"],
    "suffix": ["Category:English suffixes", "Category:Latin suffixes"],
}


def api(params: dict) -> dict:
    params.update({"format": "json", "formatversion": "2"})
    url = API + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode("utf-8"))


def members(cat: str, limit: int = 500) -> list[str]:
    out, cont = [], None
    while True:
        p = {"action": "query", "list": "categorymembers", "cmtitle": cat, "cmlimit": "500", "cmnamespace": "0"}
        if cont:
            p["cmcontinue"] = cont
        try:
            d = api(p)
        except Exception:
            break
        out += [m["title"] for m in d.get("query", {}).get("categorymembers", [])]
        cont = d.get("continue", {}).get("cmcontinue")
        if not cont or len(out) >= limit:
            break
    return out[:limit]


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"[^a-z]", "", s.lower())


def clean_form(title: str) -> str | None:
    """把页面标题变成词素形式；不合格返回 None。"""
    t = title.strip()
    if not t or t[0].isupper():          # 专有名词派生（Afghano-）不要
        return None
    if not re.fullmatch(r"-?[a-z][a-z\-]{1,24}-?", t):
        return None
    core = norm(t)
    if len(core) < 2:
        return None
    return t


def corpus_words() -> list[str]:
    con = sqlite3.connect(DB)
    words = [r[0] for r in con.execute("select word from research")]
    con.close()
    return words


def coverable(form: str, words: list[str]) -> int:
    core = norm(form)
    if len(core) < 2:
        return 0
    return sum(1 for w in words if core in norm(w))


def detect_lang(text: str) -> str:
    hits = LANG_RE.findall(text)
    return hits[0] if hits else ""


def first_sentence(text: str) -> str:
    for s in re.split(r"(?<=[.!?])\s+", text):
        s = s.strip()
        if len(s) >= 40:
            return s
    return text.strip()[:400]


def proposal_md(form: str, typ: str, page: str, url: str, quote: str, lang: str, today: str, cover: int) -> str:
    pid = norm(form) or "cand"
    return f"""---
type: {typ}              # root / prefix / suffix
form: {form}
id: {pid}               # 小写，避免与现有 id 冲突
language: {lang or '待核实'}
status: pending
source_site: en.wiktionary.org
source_page: {page}
source_url: {url}
retrieved_at: {today}
coverable_drafts: {cover}
---

## 原文摘录

> {quote}

（逐字摘自 `{url}` 的 Etymology 章节，抓取日期 {today}；未改写、未摘要替代原文。）

## 候选性质

候选来自 Wiktionary 词素分类，不是模型记忆；词形、语言阶段、原文均取自该词素页。
是否按 `entries.type = {typ}` 建档由 `scripts/review_proposals.py` 按硬条件判定。

## 拟议中文

原文只给出该词形的语言阶段与来源，未给中文对应。按标准第 9 节，中文释义须依原文补写，此处不代写。

## 关联单词

{chr(10).join('- ' + w for w in [])}

（当前 408 条草稿里，含该词形的有 {cover} 条。）

## 审核意见

- [ ] 原文可核对（链接可打开，句子逐字一致）
- [ ] 词形与语言阶段一致（{lang or '待核实'}）
- [ ] 不与现有词根重复
- [ ] 同意建档
"""


def main() -> int:
    ap = argparse.ArgumentParser(description="词素直抓线")
    ap.add_argument("--limit", type=int, default=200)
    ap.add_argument("--suffix-limit", type=int, default=20)
    ap.add_argument("--prefix-limit", type=int, default=40)
    ap.add_argument("--min-cover", type=int, default=2)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--out", default=os.path.join(ROOT, "_work", "morpheme_candidates.json"))
    args = ap.parse_args()

    words = corpus_words()
    con = sqlite3.connect(DB)
    existing = {norm(r[0]) for r in con.execute("select form from entries")}
    con.close()

    picked: list[dict] = []
    for typ, cats in CATS.items():
        budget = {"root": args.limit, "suffix": args.suffix_limit, "prefix": args.prefix_limit}[typ]
        for cat in cats:
            try:
                titles = members(cat)
            except Exception:
                continue
            for t in titles:
                if len(picked) >= args.limit + args.suffix_limit + args.prefix_limit:
                    break
                if sum(1 for p in picked if p["type"] == typ) >= budget:
                    break
                form = clean_form(t)
                if not form:
                    continue
                core = norm(form)
                if core in existing:
                    continue
                cover = coverable(form, words)
                if cover < args.min_cover:
                    continue
                if any(p["form"] == form for p in picked):
                    continue
                picked.append({"form": form, "type": typ, "page": t, "cover": cover})

    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(picked, f, ensure_ascii=False, indent=2)
    print(json.dumps({"candidates": len(picked), "by_type": {t: sum(1 for p in picked if p["type"] == t) for t in ("root", "prefix", "suffix")}}, ensure_ascii=False))
    if args.dry_run:
        return 0

    os.makedirs(PROPOSAL_DIR, exist_ok=True)
    today = datetime.now().strftime("%Y-%m-%d")
    written = skipped = 0
    for p in picked:
        path = os.path.join(PROPOSAL_DIR, f"{p['type']}-{norm(p['form'])}.md")
        if os.path.exists(path):
            skipped += 1
            continue
        try:
            rec = wiki.get_etymology("en.wiktionary.org", p["page"], "English")
        except Exception:
            skipped += 1
            time.sleep(1.0)
            continue
        text = research.clean_etymology_text(rec.get("text", "") or "")
        if len(text) < 40:
            skipped += 1
            time.sleep(1.0)
            continue
        quote = first_sentence(text)
        lang = detect_lang(text)
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(proposal_md(p["form"], p["type"], p["page"], rec.get("url") or f"https://en.wiktionary.org/wiki/{p['page']}", quote, lang, today, p["cover"]))
        written += 1
        time.sleep(1.0)

    print(json.dumps({"proposals_written": written, "skipped": skipped}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
