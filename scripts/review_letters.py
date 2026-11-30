import json, os, re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
data = json.load(open(os.path.join(ROOT, "_work", "letters_raw.json"), encoding="utf-8"))

for L, r in data.items():
    print("###", L)
    w = (r.get("wikt") or "")[:450]
    print("W:", re.sub(r"\s+", " ", w))
    k = (r.get("wiki") or "")[:380]
    print("P:", re.sub(r"\s+", " ", k))
    if r.get("wikt_err"):
        print("ERR", r["wikt_err"])
    print()
