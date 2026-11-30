import json, os, re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
d = json.load(open(os.path.join(ROOT, "_work", "roots_raw.json"), encoding="utf-8"))
for k, v in d.items():
    t = re.sub(r"\s+", " ", v.get("text") or "")
    print(f"### {k} ({v.get('page')}, {v.get('lang')})")
    print(t[:520])
    print()
