"""按字母抓取 Wikipedia 条目的 History 章节（限速重试）。"""
import json
import os
import sys
import time
import re

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import wiki  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "_work", "letters_wiki.json")

data = json.load(open(OUT, encoding="utf-8")) if os.path.exists(OUT) else {}
for c in range(ord("A"), ord("Z") + 1):
    L = chr(c)
    if data.get(L):
        continue
    for attempt in range(3):
        try:
            raw = wiki.fetch_parse("en.wikipedia.org", L)
            secs = wiki.split_sections(raw["parse"]["text"])
            hist = wiki.section_by_title(secs, "History", 2)
            if not hist:
                for t in ("Name", "Origin", "History and name"):
                    hist = wiki.section_by_title(secs, t, 2)
                    if hist:
                        break
            data[L] = re.sub(r"\s+", " ", hist)[:1500] if hist else None
            print(L, "ok", len(data[L] or ""))
            break
        except Exception as e:  # noqa: BLE001
            print(L, "retry", attempt, e)
            time.sleep(6)
    time.sleep(3)

with open(OUT, "w", encoding="utf-8") as f:
    json.dump(data, f, ensure_ascii=False, indent=2)
print("done")
