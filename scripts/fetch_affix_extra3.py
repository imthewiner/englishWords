"""补充 bi- / -ist / -ics 词源证据。"""
import json, os, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import wiki

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "_work", "affixes_raw.json")
d = json.load(open(OUT, encoding="utf-8"))

for key, page, kind in [("bi", "bi-", "prefix"), ("ist", "-ist", "suffix"), ("ics", "-ics", "suffix")]:
    try:
        r = wiki.get_etymology("en.wiktionary.org", page, "English")
        d[key] = {"page": page, "kind": kind, "text": r["text"], "url": r["url"]}
        print(key, "ok", len(r["text"] or ""), (r["text"] or "")[:100])
    except Exception as e:
        print(key, "FAIL", e)

json.dump(d, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
