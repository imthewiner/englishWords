"""补充 de-/pro-/ob-/per-/-ure 词源证据。"""
import json, os, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import wiki

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "_work", "affixes_raw.json")
d = json.load(open(OUT, encoding="utf-8"))

SPEC = [("de", "de-", "prefix", 1), ("pro", "pro-", "prefix", 1),
        ("ob", "ob-", "prefix", 1), ("per", "per-", "prefix", 1),
        ("ure", "-ure", "suffix", 1)]
for key, page, kind, which in SPEC:
    try:
        r = wiki.get_etymology("en.wiktionary.org", page, "English", which=which)
        d[key] = {"page": page, "kind": kind, "text": r["text"], "url": r["url"], "which": which}
        print(key, "ok", len(r["text"] or ""), (r["text"] or "")[:90])
    except Exception as e:
        print(key, "FAIL", e)

json.dump(d, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
