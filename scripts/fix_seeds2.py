import json, os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SEED = os.path.join(ROOT, "data", "seed")

# metr 增加 meter 变体
p = os.path.join(SEED, "roots_greek.json")
roots = json.load(open(p, encoding="utf-8"))
for r in roots:
    if r["id"] == "metr" and "meter" not in r["variants"]:
        r["variants"].append("meter")
json.dump(roots, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=2)

p = os.path.join(SEED, "words_greek.json")
words = json.load(open(p, encoding="utf-8"))
for w in words:
    seg = w["seg"]
    if seg.endswith("|y"):
        seg = seg[:-2] + "|~y"
    if w["w"] == "bibliophile":
        seg = "bibl|~io|phil|~e"
    if w["w"] == "meter":
        seg = "meter"
    if w["w"] == "diameter":
        seg = "~dia|meter"
    w["seg"] = seg
json.dump(words, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
print("fixed2")
