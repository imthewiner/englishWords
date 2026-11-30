import json, os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SEED = os.path.join(ROOT, "data", "seed")
p = os.path.join(SEED, "words_latin2.json")
words = json.load(open(p, encoding="utf-8"))
fix = {
    "management": "man|~age|ment_suf:ment",
    "commitment": "com|mit|ment_suf:ment",
}
for w in words:
    if w["w"] in fix:
        w["seg"] = fix[w["w"]]
json.dump(words, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
print("fixed4")
