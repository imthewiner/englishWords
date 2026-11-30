import json, os, re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
letters = json.load(open(os.path.join(ROOT, "_work", "letters_raw.json"), encoding="utf-8"))
wiki = json.load(open(os.path.join(ROOT, "_work", "letters_wiki.json"), encoding="utf-8"))

for c in range(ord("A"), ord("Z") + 1):
    L = chr(c)
    rec = letters.get(L, {})
    print("###", L)
    print("W:", re.sub(r"\s+", " ", rec.get("wikt") or "")[:500])
    print("P:", re.sub(r"\s+", " ", (wiki.get(L) or ""))[:700])
    print()
