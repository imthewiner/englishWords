"""模板优先切分：从 kaikki etymology_templates 取真实拆分，写 word_templates 表。

规则（维护者 2026-12-01）：
  - 只认 prefix / suffix / compound / affix / confix 模板；
  - 模板部件拼接必须等于单词（忽略大小写与连字符），不等就丢弃；
  - 至少 2 个部件。

用法：python scripts/build_templates.py [--limit-lines N]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(ROOT, "data", "db", "etymology.db")
MASTER = os.path.join(ROOT, "data", "wordlists", "master.txt")
KAIKKI = os.path.join(ROOT, "_work", "kaikki-en.jsonl")

WORD_RE = re.compile(r'"word":\s*"([^"]{1,40})"')
TEMPLATES = {"prefix", "suffix", "compound", "affix", "confix"}
LANG_CODES = {
    "en", "eng", "english", "ine-pro", "gem-pro", "itc-pro", "grk-pro", "la", "grc",
    "ang", "enm", "fro", "frm", "dum", "non", "de", "nl", "fr", "it", "es", "ar", "sa", "he",
    "goh", "gmh", "pro", "cel-pro", "sla-pro", "LL.", "ML.",
}


def norm(s: str) -> str:
    return re.sub(r"[^a-z]", "", (s or "").lower())


def load_master() -> set[str]:
    with open(MASTER, encoding="utf-8") as f:
        return {l.strip() for l in f if l.strip()}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit-lines", type=int, default=0)
    ap.add_argument("--out", default=os.path.join(ROOT, "_work", "templates.json"))
    args = ap.parse_args()

    master = load_master()
    tpl: dict[str, dict] = {}
    n = hits = 0
    t0 = time.time()
    with open(KAIKKI, encoding="utf-8") as f:
        for line in f:
            n += 1
            if args.limit_lines and n > args.limit_lines:
                break
            m = WORD_RE.search(line[:400])
            if not m:
                continue
            word = m.group(1).strip().lower()
            if word not in master:
                continue
            hits += 1
            try:
                o = json.loads(line)
            except Exception:
                continue
            for t in o.get("etymology_templates") or []:
                name = str(t.get("name", "")).lower()
                if name not in TEMPLATES:
                    continue
                a = t.get("args") or {}
                parts = []
                for k in sorted(a, key=lambda x: (len(str(x)), str(x))):
                    if not str(k).isdigit():
                        continue
                    v = str(a[k]).strip()
                    if not v or v.lower() in LANG_CODES:
                        continue
                    parts.append(v)
                if len(parts) < 2:
                    continue
                if norm("".join(parts)) != norm(word):
                    continue
                cur = tpl.get(word)
                if cur is None or len(parts) > len(cur["parts"]):
                    tpl[word] = {"word": word, "parts": parts, "template": name}

    con = sqlite3.connect(DB, timeout=30)
    con.execute(
        "create table if not exists word_templates(word text primary key, parts_json text, template text, built_at text)"
    )
    con.execute("delete from word_templates")
    con.executemany(
        "insert or replace into word_templates(word,parts_json,template,built_at) values(?,?,?,datetime('now'))",
        [(w, json.dumps(v["parts"], ensure_ascii=False), v["template"]) for w, v in tpl.items()],
    )
    con.commit()
    print(
        json.dumps(
            {
                "lines": n,
                "master_hits": hits,
                "templates": len(tpl),
                "seconds": round(time.time() - t0, 1),
                "sample": list(tpl.items())[:5],
            },
            ensure_ascii=False,
        )
    )
    with open(args.out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(tpl, f, ensure_ascii=False, indent=1)
    con.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
