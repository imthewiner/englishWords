"""抓取英语前缀/后缀的词源原文（Wiktionary English 章节）。"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import wiki  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "_work", "affixes_raw.json")

SPEC = [
    ("trans", "trans-", "prefix"),
    ("pre", "pre-", "prefix"),
    ("re", "re-", "prefix"),
    ("sub", "sub-", "prefix"),
    ("con", "con-", "prefix"),
    ("dis", "dis-", "prefix"),
    ("in", "in-", "prefix"),
    ("ex", "ex-", "prefix"),
    ("inter", "inter-", "prefix"),
    ("anti", "anti-", "prefix"),
    ("un", "un-", "prefix"),
    ("non", "non-", "prefix"),
    ("mis", "mis-", "prefix"),
    ("ad", "ad-", "prefix"),
    ("tion", "-tion", "suffix"),
    ("ment", "-ment", "suffix"),
    ("able", "-able", "suffix"),
    ("ive", "-ive", "suffix"),
    ("ous", "-ous", "suffix"),
    ("al", "-al", "suffix"),
    ("ic", "-ic", "suffix"),
    ("ity", "-ity", "suffix"),
    ("ize", "-ize", "suffix"),
    ("fy", "-fy", "suffix"),
    ("er", "-er", "suffix"),
    ("ism", "-ism", "suffix"),
]

data = json.load(open(OUT, encoding="utf-8")) if os.path.exists(OUT) else {}
for aid, page, kind in SPEC:
    if aid in data and data[aid].get("text"):
        continue
    try:
        r = wiki.get_etymology("en.wiktionary.org", page, "English")
        data[aid] = {"page": page, "kind": kind, "text": r["text"], "url": r["url"]}
        print(aid, "ok", len(r["text"] or ""))
    except Exception as e:  # noqa: BLE001
        data[aid] = {"page": page, "kind": kind, "text": None, "err": str(e)[:100]}
        print(aid, "FAIL", e)

with open(OUT, "w", encoding="utf-8") as f:
    json.dump(data, f, ensure_ascii=False, indent=2)
print("done", sum(1 for v in data.values() if v.get("text")), "/", len(SPEC))
