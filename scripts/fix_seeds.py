import json, os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SEED = os.path.join(ROOT, "data", "seed")

# 1) 词根变体补充
for fn in ("roots_latin.json",):
    p = os.path.join(SEED, fn)
    data = json.load(open(p, encoding="utf-8"))
    for r in data:
        if r["id"] == "patr":
            r["variants"] = ["patr", "pater"]
        if r["id"] == "matr":
            r["variants"] = ["matr", "mater"]
        if r["id"] == "ten" and "tend" not in r["variants"]:
            r["variants"].append("tend")
    json.dump(data, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=2)

# 2) 词缀变体补充
p = os.path.join(SEED, "affixes.json")
aff = json.load(open(p, encoding="utf-8"))
for a in aff:
    if a["id"] == "sub" and "su" not in a["variants"]:
        a["variants"].append("su")
json.dump(aff, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=2)

# 3) 单词切分修正
special = {
    "suspect": "su|spect",
    "paternal": "pater|~n|al",
    "paternity": "pater|~n|ity",
    "maternal": "mater|~n|al",
    "maternity": "mater|~n|ity",
}
for fn in ("words_latin1.json", "words_latin2.json", "words_greek.json"):
    p = os.path.join(SEED, fn)
    words = json.load(open(p, encoding="utf-8"))
    for w in words:
        if w["w"] in special:
            w["seg"] = special[w["w"]]
            continue
        w["seg"] = w["seg"].replace("in_loc|", "in_loc:in|").replace("in_neg|", "in_neg:in|")
    json.dump(words, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=2)

print("fixed")
