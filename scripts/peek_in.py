import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import wiki

data = wiki.fetch_parse("en.wiktionary.org", "in-")
secs = wiki.split_sections(data["parse"]["text"])
lang = wiki.language_section(secs, "English")
for s in lang:
    if s["level"] == 3 and s["title"].startswith("Etymology"):
        print("==", s["id"])
        print(wiki.strip_tags(s["body"])[:600])
