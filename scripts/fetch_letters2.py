"""抓取 26 字母（Wiktionary Translingual）与 22 个西闪米特字母名词源。失败可重跑，已有缓存会复用。"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import wiki  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "_work", "letters_raw.json")

SEMITIC = [
    ("A", "aleph"), ("B", "beth"), ("C", "gimel"), ("D", "daleth"), ("E", "he"),
    ("F", "waw"), ("G", "gimel"), ("H", "heth"), ("I", "yodh"), ("J", "yodh"),
    ("K", "kaph"), ("L", "lamed"), ("M", "mem"), ("N", "nun"), ("O", "ayin"),
    ("P", "pe"), ("Q", "qoph"), ("R", "resh"), ("S", "shin"), ("T", "taw"),
    ("U", "waw"), ("V", "waw"), ("W", "waw"), ("X", "samekh"), ("Y", "yodh"),
    ("Z", "zayin"),
]

data = {}
path = OUT
if os.path.exists(path):
    data = json.load(open(path, encoding="utf-8"))

names = {}
for letter, sem in SEMITIC:
    if sem in names:
        continue
    try:
        r = wiki.get_etymology("en.wiktionary.org", sem, "English")
        names[sem] = r["text"]
        print(sem, "ok", (r["text"] or "")[:70])
    except Exception as e:  # noqa: BLE001
        names[sem] = None
        print(sem, "FAIL", e)

for c in range(ord("A"), ord("Z") + 1):
    L = chr(c)
    rec = data.get(L, {"letter": L})
    if not rec.get("wikt"):
        try:
            rec["wikt"] = wiki.get_etymology("en.wiktionary.org", L, "Translingual")["text"]
            print(L, "ok")
        except Exception as e:  # noqa: BLE001
            rec["wikt_err"] = str(e)[:120]
            print(L, "FAIL", e)
    data[L] = rec

data["_semitics"] = names
with open(OUT, "w", encoding="utf-8") as f:
    json.dump(data, f, ensure_ascii=False, indent=2)
print("done")
