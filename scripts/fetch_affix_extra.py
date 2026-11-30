"""补齐 in-(否定) 与 -ify 的词源证据。"""
import json, os, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import wiki

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "_work", "affixes_raw.json")
d = json.load(open(OUT, encoding="utf-8"))

for key, page, which in [("in_neg", "in-", 3), ("ify", "-ify", 1)]:
    try:
        r = wiki.get_etymology("en.wiktionary.org", page, "English", which=which)
        d[key] = {"page": page, "kind": "prefix" if key == "in_neg" else "suffix", "text": r["text"], "url": r["url"], "which": which}
        print(key, "ok", len(r["text"] or ""), (r["text"] or "")[:120])
    except Exception as e:
        print(key, "FAIL", e)

json.dump(d, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
