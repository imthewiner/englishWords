import json, os, re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
d = json.load(open(os.path.join(ROOT, "_work", "affixes_raw.json"), encoding="utf-8"))
for k, v in d.items():
    t = re.sub(r"\s+", " ", v.get("text") or "")
    print(f"### {k} ({v.get('page')})", t[:400])
    print()
