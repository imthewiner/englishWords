"""抓取 26 个字母的词源证据：Wiktionary Translingual 词源 + Wikipedia 历史章节。"""
import os
import re
import sys
import json

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import wiki  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "_work", "letters_raw.json")

letters = [chr(c) for c in range(ord("A"), ord("Z") + 1)]
res = {}
for L in letters:
    rec = {"letter": L}
    try:
        rec["wikt"] = wiki.get_etymology("en.wiktionary.org", L, "Translingual")["text"]
    except Exception as e:  # noqa: BLE001
        rec["wikt_err"] = str(e)[:120]
    try:
        data = wiki.fetch_parse("en.wikipedia.org", L)
        secs = wiki.split_sections(data["parse"]["text"])
        hist = wiki.section_by_title(secs, "History", 2)
        if not hist:
            # 英文维基字母条目多为 "History" 或 "Name" 章节
            for t in ("History", "Name", "Origin"):
                hist = wiki.section_by_title(secs, t, 2)
                if hist:
                    break
        rec["wiki"] = re.sub(r"\s+", " ", hist)[:900] if hist else None
    except Exception as e:  # noqa: BLE001
        rec["wiki_err"] = str(e)[:120]
    res[L] = rec

with open(OUT, "w", encoding="utf-8") as f:
    json.dump(res, f, ensure_ascii=False, indent=2)
print("done", len(res))
