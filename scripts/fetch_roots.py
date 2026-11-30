"""抓取拉丁/希腊词根词源的原文证据（Wiktionary 对应语言章节）。"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import wiki  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "_work", "roots_raw.json")

SPEC = [
    # (词根 id, 页面, 语言)
    ("fer", "fero", "Latin"),
    ("port", "porto", "Latin"),
    ("duc", "duco", "Latin"),
    ("dic", "dico", "Latin"),
    ("scrib", "scribo", "Latin"),
    ("spect", "specto", "Latin"),
    ("vid", "video", "Latin"),
    ("aud", "audio", "Latin"),
    ("mit", "mitto", "Latin"),
    ("cap", "capio", "Latin"),
    ("ten", "teneo", "Latin"),
    ("tract", "traho", "Latin"),
    ("ject", "iacio", "Latin"),
    ("vert", "verto", "Latin"),
    ("struct", "struo", "Latin"),
    ("form", "forma", "Latin"),
    ("pos", "pono", "Latin"),
    ("gress", "gradior", "Latin"),
    ("ven", "venio", "Latin"),
    ("reg", "rego", "Latin"),
    ("pel", "pello", "Latin"),
    ("viv", "vivo", "Latin"),
    ("fac", "facio", "Latin"),
    ("lingu", "lingua", "Latin"),
    ("corp", "corpus", "Latin"),
    ("ped", "pes", "Latin"),
    ("man", "manus", "Latin"),
    ("terr", "terra", "Latin"),
    ("aqu", "aqua", "Latin"),
    ("leg", "lego", "Latin"),
    ("voc", "vox", "Latin"),
    ("nomin", "nomen", "Latin"),
    ("patr", "pater", "Latin"),
    ("matr", "mater", "Latin"),
    ("ment", "mens", "Latin"),
    ("graph", "γράφω", "Ancient Greek"),
    ("log", "λόγος", "Ancient Greek"),
    ("phon", "φωνή", "Ancient Greek"),
    ("soph", "σοφός", "Ancient Greek"),
    ("phil", "φίλος", "Ancient Greek"),
    ("psych", "ψυχή", "Ancient Greek"),
    ("bio", "βίος", "Ancient Greek"),
    ("geo", "γῆ", "Ancient Greek"),
    ("therm", "θερμός", "Ancient Greek"),
    ("hydr", "ὕδωρ", "Ancient Greek"),
    ("chron", "χρόνος", "Ancient Greek"),
    ("metr", "μέτρον", "Ancient Greek"),
    ("morph", "μορφή", "Ancient Greek"),
    ("path", "πάθος", "Ancient Greek"),
    ("tele", "τῆλε", "Ancient Greek"),
    ("micro", "μικρός", "Ancient Greek"),
    ("mega", "μέγας", "Ancient Greek"),
    ("poly", "πολύς", "Ancient Greek"),
    ("mono", "μόνος", "Ancient Greek"),
    ("auto", "αὐτός", "Ancient Greek"),
    ("demo", "δῆμος", "Ancient Greek"),
    ("crat", "κράτος", "Ancient Greek"),
    ("arch", "ἀρχή", "Ancient Greek"),
    ("cycl", "κύκλος", "Ancient Greek"),
    ("aster", "ἄστρον", "Ancient Greek"),
    ("kine", "κίνησις", "Ancient Greek"),
    ("bibl", "βιβλίον", "Ancient Greek"),
    ("onym", "ὄνομα", "Ancient Greek"),
    ("pseud", "ψευδής", "Ancient Greek"),
    ("orth", "ὀρθός", "Ancient Greek"),
    ("pan", "πᾶς", "Ancient Greek"),
]

data = json.load(open(OUT, encoding="utf-8")) if os.path.exists(OUT) else {}
for rid, page, lang in SPEC:
    if rid in data and data[rid].get("text"):
        continue
    try:
        r = wiki.get_etymology("en.wiktionary.org", page, lang)
        data[rid] = {"page": page, "lang": lang, "text": r["text"], "url": r["url"]}
        print(rid, "ok", len(r["text"] or ""))
    except Exception as e:  # noqa: BLE001
        data[rid] = {"page": page, "lang": lang, "text": None, "err": str(e)[:100]}
        print(rid, "FAIL", e)

with open(OUT, "w", encoding="utf-8") as f:
    json.dump(data, f, ensure_ascii=False, indent=2)
print("done", sum(1 for v in data.values() if v.get("text")), "/", len(SPEC))
