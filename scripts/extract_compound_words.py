"""从 kaikki etymology_templates 抽 name=compound 的词形名单（DXK-74 回滚用）。

口径（维护者 2026-12-01 巡检要求）：
  - 只认 etymology_templates 里 name=compound 的模板；
  - 词形必须在 master.txt；
  - 只要出现过 compound 模板即入名单，不要求拼接全等（名单用于回滚，宁全勿漏）。

输出 `_work/compound_words.json`：
  {"count": N, "words": {"word": {"parts": [...], "templates": k}}}

用法：python scripts/extract_compound_words.py [--out ...]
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
KAIKKI = os.path.join(ROOT, "_work", "kaikki-en.jsonl")
MASTER = os.path.join(ROOT, "data", "wordlists", "master.txt")
OUT = os.path.join(ROOT, "_work", "compound_words.json")

WORD_RE = re.compile(r'"word":\s*"([^"]{1,60})"')
COMPOUND_NAMES = {"compound", "com"}
NAME_RE = re.compile(r'"name":\s*"(?:compound|com)"')
LANG_CODES = {
    "en", "eng", "english", "ine-pro", "gem-pro", "itc-pro", "grk-pro", "la", "grc",
    "ang", "enm", "fro", "frm", "dum", "non", "de", "nl", "fr", "it", "es", "ar", "sa", "he",
    "goh", "gmh", "pro", "cel-pro", "sla-pro", "LL.", "ML.",
}


def norm(s: str) -> str:
    return re.sub(r"[^a-z]", "", (s or "").lower())


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=OUT)
    args = ap.parse_args()

    with open(MASTER, encoding="utf-8", errors="replace") as f:
        master = {l.strip().lower() for l in f if l.strip()}

    words: dict[str, dict] = {}
    n = hits = 0
    t0 = time.time()
    with open(KAIKKI, encoding="utf-8") as f:
        for line in f:
            n += 1
            if not NAME_RE.search(line):
                continue
            try:
                o = json.loads(line)
            except Exception:
                continue
            word = str(o.get("word", "")).strip().lower()
            if word not in master:
                continue
            hits += 1
            for t in o.get("etymology_templates") or []:
                if str(t.get("name", "")).lower() not in COMPOUND_NAMES:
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
                cur = words.setdefault(word, {"parts": [], "templates": 0, "langs": []})
                cur["templates"] += 1
                lang = str(a.get("1", "")).strip().lower()
                if lang and lang not in cur["langs"]:
                    cur["langs"].append(lang)
                if len(parts) > len(cur["parts"]):
                    cur["parts"] = parts

    out = {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "source": "_work/kaikki-en.jsonl etymology_templates[name in {compound,com}]",
        "master_scan": len(master),
        "lines": n,
        "hits": hits,
        "count": len(words),
        "words": dict(sorted(words.items())),
    }
    with open(args.out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print(json.dumps({"lines": n, "hits": hits, "count": len(words),
                      "out": os.path.relpath(args.out, ROOT),
                      "elapsed_sec": round(time.time() - t0, 1)}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
