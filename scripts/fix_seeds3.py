import json, os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SEED = os.path.join(ROOT, "data", "seed")

p = os.path.join(SEED, "roots_greek.json")
roots = json.load(open(p, encoding="utf-8"))
for r in roots:
    if r["id"] == "crat" and "crac" not in r["variants"]:
        r["variants"].append("crac")
    if r["id"] == "kine" and "cine" not in r["variants"]:
        r["variants"].append("cine")
json.dump(roots, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=2)

p = os.path.join(SEED, "words_greek.json")
words = json.load(open(p, encoding="utf-8"))
fix = {
    "bibliography": "bibl|~io|graph|~y",
    "democracy": "demo|crac|~y",
    "aristocracy": "~aristo|crac|~y",
    "bureaucracy": "~bureau|crac|~y",
    "astronomy": "astro|~nom|~y",
    "cinema": "cine|~ma",
}
for w in words:
    if w["w"] in fix:
        w["seg"] = fix[w["w"]]
json.dump(words, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
print("fixed3")
