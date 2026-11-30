import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import wiki

data = wiki.fetch_parse("en.wiktionary.org", "in-")
secs = wiki.split_sections(data["parse"]["text"])
for s in secs:
    if s["level"] <= 4:
        print(s["level"], s["id"], "|", s["title"])
