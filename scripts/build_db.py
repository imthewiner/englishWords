"""
把 seed 数据、抓取到的词源原文合并校验，生成 SQLite 数据库与 Markdown 文档。

用法：python scripts/build_db.py
产出：
  data/db/etymology.db
  data/md/letters/*.md  data/md/roots/*.md  data/md/affixes/*.md  data/md/00-索引.md
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import sys
from datetime import date, datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SEED = os.path.join(ROOT, "data", "seed")
WORK = os.path.join(ROOT, "_work")
DB_PATH = os.path.join(ROOT, "data", "db", "etymology.db")
MD_DIR = os.path.join(ROOT, "data", "md")

sys.path.insert(0, os.path.join(ROOT, "scripts"))
from db_schema import ensure_schema  # noqa: E402

TODAY = date.today().isoformat()


def load(name):
    with open(os.path.join(SEED, name), encoding="utf-8") as f:
        return json.load(f)


LETTERS = load("letters.json")
ROOTS = load("roots_latin.json") + load("roots_greek.json")
AFFIXES = load("affixes.json")
WORDS = load("words_latin1.json") + load("words_latin2.json") + load("words_greek.json")

ROOTS_RAW = json.load(open(os.path.join(WORK, "roots_raw.json"), encoding="utf-8"))
AFFIX_RAW = json.load(open(os.path.join(WORK, "affixes_raw.json"), encoding="utf-8"))
LETTER_RAW = json.load(open(os.path.join(WORK, "letters_raw.json"), encoding="utf-8"))
LETTER_WIKI = json.load(open(os.path.join(WORK, "letters_wiki.json"), encoding="utf-8"))


# ---------- 文本清理 ----------
def clean(text: str | None, limit: int = 520) -> str:
    if not text:
        return ""
    text = re.sub(r"\[edit\]", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    # 去掉维基条目开头常见的图示标签串（如 "Egyptian Pr Phoenician bēt ..."）
    sentences = re.split(r"(?<=[.!?])\s+", text)
    picked = []
    for s in sentences:
        if len(s) < 55 and not picked:
            continue
        picked.append(s)
        if sum(len(x) for x in picked) > limit:
            break
    out = " ".join(picked).strip()
    if not out:
        out = text
    if len(out) > limit:
        # 截断时退到最近的词边界，并显式标注省略，避免读者误以为原文到此为止
        cut = out[: limit - 2].rsplit(" ", 1)[0].rstrip(" ,;:")
        return cut + " …"
    return out.rstrip()


def quote_for_root(rid: str) -> tuple[str, str, str]:
    rec = ROOTS_RAW.get(rid) or {}
    return clean(rec.get("text")), "en.wiktionary.org", rec.get("page", "")


def quote_for_affix(aid: str) -> tuple[str, str, str]:
    rec = AFFIX_RAW.get(aid) or {}
    return clean(rec.get("text")), "en.wiktionary.org", rec.get("page", "")


# ---------- 词素解析 ----------
class Mori:
    def __init__(self):
        self.items = {}
        self.variants = {}
        for r in ROOTS:
            self.items[r["id"]] = {
                "id": r["id"], "type": "root", "form": r["form"],
                "variants": r.get("variants", [r["form"]]) + [r["form"]],
                "existing": True,
            }
        for a in AFFIXES:
            self.items[a["id"]] = {
                "id": a["id"], "type": a["kind"], "form": a["form"],
                "variants": a.get("variants", []) + [a["form"].strip("-")],
                "existing": True,
            }
        # 变体索引
        for mid, m in self.items.items():
            for v in m["variants"]:
                v = v.strip("-")
                if v:
                    self.variants.setdefault(v.lower(), []).append(mid)

    def resolve(self, token: str):
        if ":" in token:
            mid, surface = token.split(":", 1)
            if mid in self.items:
                return mid, surface
            raise KeyError(f"unknown id {mid} in token {token}")
        low = token.lower()
        if low in self.items:
            return low, token
        cands = self.variants.get(low, [])
        if len(cands) == 1:
            return cands[0], token
        if len(cands) > 1:
            raise KeyError(f"ambiguous token {token}: {cands}")
        raise KeyError(f"cannot resolve token {token}")


MORI = Mori()
SEG_ERRORS = []


def parse_seg(word: str, seg: str):
    parts = []
    surface_total = ""
    for raw in seg.split("|"):
        if raw.startswith("~"):
            surf = raw[1:]
            parts.append({"kind": "link", "id": None, "surface": surf})
            surface_total += surf
            continue
        mid, surf = MORI.resolve(raw)
        parts.append({"kind": "morpheme", "id": mid, "surface": surf})
        surface_total += surf
    if surface_total.lower() != word.lower():
        SEG_ERRORS.append((word, seg, surface_total))
    # 计算偏移
    pos = 0
    for p in parts:
        p["start"] = pos
        p["end"] = pos + len(p["surface"])
        pos = p["end"]
    return parts


WORD_RECORDS = []
seen = set()
for w in WORDS:
    if w["w"] in seen:
        SEG_ERRORS.append((w["w"], "duplicate", ""))
        continue
    seen.add(w["w"])
    try:
        parts = parse_seg(w["w"], w["seg"])
    except KeyError as e:
        SEG_ERRORS.append((w["w"], w["seg"], str(e)))
        continue
    WORD_RECORDS.append({**w, "parts": parts})


def family_words(mid: str):
    out = []
    for wr in WORD_RECORDS:
        if any(p["id"] == mid for p in wr["parts"]):
            out.append(wr)
    out.sort(key=lambda x: (x["root"] != mid, len(x["w"])))
    return out


# ---------- 数据库 ----------
def build_db():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    if os.path.exists(DB_PATH):
        backup = DB_PATH.replace(".db", f".before-rebuild-{datetime.now():%Y%m%d-%H%M%S}.db")
        shutil.copy2(DB_PATH, backup)
        print("backup:", backup)
        os.remove(DB_PATH)
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()
    cur.executescript(
        """
        CREATE TABLE entries (
          id TEXT PRIMARY KEY,
          type TEXT NOT NULL,           -- letter / root / prefix / suffix
          form TEXT NOT NULL,
          display TEXT,
          meaning_zh TEXT,
          meaning_en TEXT,
          language TEXT,
          etymon TEXT,
          origin_zh TEXT,
          chain_json TEXT,
          uncertain INTEGER DEFAULT 0,
          extra_json TEXT,
          family_count INTEGER DEFAULT 0
        );
        CREATE TABLE words (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          word TEXT UNIQUE NOT NULL,
          pos TEXT,
          gloss_zh TEXT,
          root_id TEXT
        );
        CREATE TABLE word_parts (
          word_id INTEGER NOT NULL,
          seq INTEGER NOT NULL,
          morpheme_id TEXT,
          surface TEXT NOT NULL,
          start_pos INTEGER,
          end_pos INTEGER,
          kind TEXT,
          PRIMARY KEY (word_id, seq)
        );
        CREATE TABLE evidence (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          entry_id TEXT NOT NULL,
          label TEXT,
          site TEXT,
          page TEXT,
          quote TEXT,
          retrieved_at TEXT
        );
        CREATE INDEX idx_words_root ON words(root_id);
        CREATE INDEX idx_parts_mid ON word_parts(morpheme_id);
        CREATE INDEX idx_evidence_entry ON evidence(entry_id);
        """
    )
    ensure_schema(con)

    # 字母
    for L in LETTERS:
        extra = {
            "glyph": L["glyph"], "ipa": L["ipa"], "ancestor": L["ancestor"],
            "ancestor_meaning": L["ancestor_meaning"], "phonetic": L["phonetic"],
            "theme": L.get("theme"), "letter": L["id"],
        }
        cur.execute(
            "INSERT INTO entries(id,type,form,display,meaning_zh,meaning_en,language,origin_zh,chain_json,uncertain,extra_json) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (L["id"], "letter", L["id"], L["id"], L["ancestor_meaning"], "", "字母", L["origin"],
             json.dumps(L["chain"], ensure_ascii=False), 0, json.dumps(extra, ensure_ascii=False)),
        )
        wikt_q = clean(LETTER_RAW.get(L["id"], {}).get("wikt"), 620)
        wiki_q = clean(LETTER_WIKI.get(L["id"]), 700)
        if wikt_q:
            cur.execute(
                "INSERT INTO evidence(entry_id,label,site,page,quote,retrieved_at) VALUES(?,?,?,?,?,?)",
                (L["id"], "维基词典 · 字母词源", "en.wiktionary.org", L["id"], wikt_q, TODAY),
            )
        if wiki_q:
            cur.execute(
                "INSERT INTO evidence(entry_id,label,site,page,quote,retrieved_at) VALUES(?,?,?,?,?,?)",
                (L["id"], "维基百科 · 字母历史", "en.wikipedia.org", L["id"], wiki_q, TODAY),
            )

    # 词根
    for r in ROOTS:
        q, site, page = quote_for_root(r["id"])
        cur.execute(
            "INSERT INTO entries(id,type,form,display,meaning_zh,meaning_en,language,etymon,origin_zh,chain_json,uncertain,extra_json) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (r["id"], "root", r["form"], r["form"] + "-", r["meaning"], r.get("meaning_en", ""),
             r.get("language", ""), r.get("etymon", ""), r["origin"],
             json.dumps(r["chain"], ensure_ascii=False), 1 if r.get("uncertain") else 0,
             json.dumps({"variants": r.get("variants", [])}, ensure_ascii=False)),
        )
        if q:
            cur.execute(
                "INSERT INTO evidence(entry_id,label,site,page,quote,retrieved_at) VALUES(?,?,?,?,?,?)",
                (r["id"], "维基词典 · 词源", site, page, q, TODAY),
            )

    # 词缀
    for a in AFFIXES:
        q, site, page = quote_for_affix(a["id"])
        cur.execute(
            "INSERT INTO entries(id,type,form,display,meaning_zh,meaning_en,language,origin_zh,chain_json,uncertain,extra_json) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (a["id"], a["kind"], a["form"], a["form"], a["meaning"], "",
             a.get("language", ""), a["origin"],
             json.dumps(a["chain"], ensure_ascii=False), 0,
             json.dumps({"variants": a.get("variants", [])}, ensure_ascii=False)),
        )
        if q:
            cur.execute(
                "INSERT INTO evidence(entry_id,label,site,page,quote,retrieved_at) VALUES(?,?,?,?,?,?)",
                (a["id"], "维基词典 · 词缀词源", site, page, q, TODAY),
            )

    # 单词
    for wr in WORD_RECORDS:
        cur.execute(
            "INSERT INTO words(word,pos,gloss_zh,root_id) VALUES(?,?,?,?)",
            (wr["w"], wr.get("pos", ""), wr.get("gloss", ""), wr.get("root")),
        )
        wid = cur.lastrowid
        for i, p in enumerate(wr["parts"]):
            cur.execute(
                "INSERT INTO word_parts(word_id,seq,morpheme_id,surface,start_pos,end_pos,kind) VALUES(?,?,?,?,?,?,?)",
                (wid, i, p["id"], p["surface"], p["start"], p["end"], p["kind"]),
            )

    # 家族计数
    cur.execute(
        """
        UPDATE entries SET family_count = (
          SELECT COUNT(DISTINCT wp.word_id) FROM word_parts wp WHERE wp.morpheme_id = entries.id
        )
        """
    )
    con.commit()
    con.close()


# ---------- Markdown ----------
def md_escape(s: str) -> str:
    return s.replace("|", "｜")


def seg_md(wr, highlight: str | None = None):
    out = []
    for p in wr["parts"]:
        if p["kind"] == "link":
            out.append(p["surface"])
        elif p["id"] == highlight:
            out.append(f"**{p['surface']}**")
        else:
            out.append(p["surface"])
    return md_escape(" + ".join(x for x in out if x))


def write_md():
    for sub in ("letters", "roots", "affixes"):
        path = os.path.join(MD_DIR, sub)
        os.makedirs(path, exist_ok=True)

    # 索引
    lines = ["# 英语单词词源知识库 · 总索引", "", f"生成日期：{TODAY}", "",
             f"- 字母：{len(LETTERS)}", f"- 词根：{len(ROOTS)}",
             f"- 前缀/后缀：{len(AFFIXES)}", f"- 单词：{len(WORD_RECORDS)}", "",
             "## 字母", ""]
    lines += [f"- [{L['id']}](letters/{L['id']}.md) — {L['ancestor_meaning']}" for L in LETTERS]
    lines += ["", "## 拉丁语词根", ""]
    for r in ROOTS:
        if r["language"].startswith("拉丁"):
            lines.append(f"- [{r['form']}](roots/{r['id']}.md) — {r['meaning']}")
    lines += ["", "## 古希腊语词根", ""]
    for r in ROOTS:
        if not r["language"].startswith("拉丁"):
            lines.append(f"- [{r['form']}](roots/{r['id']}.md) — {r['meaning']}")
    lines += ["", "## 前缀", ""]
    for a in AFFIXES:
        if a["kind"] == "prefix":
            lines.append(f"- [{a['form']}](affixes/{a['id']}.md) — {a['meaning']}")
    lines += ["", "## 后缀", ""]
    for a in AFFIXES:
        if a["kind"] == "suffix":
            lines.append(f"- [{a['form']}](affixes/{a['id']}.md) — {a['meaning']}")
    with open(os.path.join(MD_DIR, "00-索引.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")

    # 字母
    for L in LETTERS:
        q_wikt = clean(LETTER_RAW.get(L["id"], {}).get("wikt"), 900)
        q_wiki = clean(LETTER_WIKI.get(L["id"]), 900)
        md = [f"# 字母 {L['id']}", "",
              f"> {L['ancestor']} · {L['ancestor_meaning']}", "",
              "## 起源", "", L["origin"], "",
              "## 形制演变", "", "| 阶段 | 字形 | 说明 |", "| --- | --- | --- |"]
        for c in L["chain"]:
            md.append(f"| {c['stage']} | {c['form']} | {c['note']} |")
        md += ["", "## 语音", "", f"- 名称读音：{L['ipa']}", f"- 用法：{L['phonetic']}", "",
               "## 证据原文", ""]
        if q_wikt:
            md += ["> " + q_wikt, "", f"来源：Wiktionary 条目 “{L['id']}”（Translingual 词源），抓取于 {TODAY}。", ""]
        if q_wiki:
            md += ["> " + q_wiki, "", f"来源：Wikipedia 条目 “{L['id']}”（History 章节），抓取于 {TODAY}。", ""]
        roots = [r for r in ROOTS if r["form"].lower().startswith(L["id"].lower())]
        if roots:
            md += ["## 以该字母开头的词根", ""]
            md += [f"- [{r['form']}]({r['id']}.md) — {r['meaning']}" for r in roots]
        with open(os.path.join(MD_DIR, "letters", f"{L['id']}.md"), "w", encoding="utf-8") as f:
            f.write("\n".join(md) + "\n")

    # 词根
    for r in ROOTS:
        q, site, page = quote_for_root(r["id"])
        fam = family_words(r["id"])
        md = [f"# 词根 {r['form']}-", "",
              f"> {r['language']} {r['etymon']} — {r['meaning']}", "",
              "## 词源", "", r["origin"], "",
              "## 演变链", ""]
        md += [f"{i+1}. {c}" for i, c in enumerate(r["chain"])]
        if r.get("uncertain"):
            md += ["", "> 说明：该词根的更早来源在学界仍有争议，正文已标注存疑之处。"]
        md += ["", f"## 同族词（{len(fam)}）", "", "| 单词 | 词性 | 释义 | 拆解 |", "| --- | --- | --- | --- |"]
        for wr in fam:
            md.append(f"| {wr['w']} | {wr.get('pos','')} | {wr.get('gloss','')} | {seg_md(wr, r['id'])} |")
        md += ["", "## 证据原文", "", "> " + q if q else "> （未抓取到）", "",
               f"来源：Wiktionary 条目 “{page}”（{r['language']} 词源），抓取于 {TODAY}。"]
        with open(os.path.join(MD_DIR, "roots", f"{r['id']}.md"), "w", encoding="utf-8") as f:
            f.write("\n".join(md) + "\n")

    # 词缀
    for a in AFFIXES:
        q, site, page = quote_for_affix(a["id"])
        fam = family_words(a["id"])
        md = [f"# {'前缀' if a['kind']=='prefix' else '后缀'} {a['form']}", "",
              f"> {a['meaning']}", "", "## 词源", "", a["origin"], "", "## 演变链", ""]
        md += [f"{i+1}. {c}" for i, c in enumerate(a["chain"])]
        md += ["", f"## 相关单词（{len(fam)}）", "", "| 单词 | 词性 | 释义 | 拆解 |", "| --- | --- | --- | --- |"]
        for wr in fam:
            md.append(f"| {wr['w']} | {wr.get('pos','')} | {wr.get('gloss','')} | {seg_md(wr, a['id'])} |")
        md += ["", "## 证据原文", "", "> " + q if q else "> （未抓取到）", "",
               f"来源：Wiktionary 条目 “{page}”（English 词源），抓取于 {TODAY}。"]
        with open(os.path.join(MD_DIR, "affixes", f"{a['id']}.md"), "w", encoding="utf-8") as f:
            f.write("\n".join(md) + "\n")


if __name__ == "__main__":
    if SEG_ERRORS:
        print("SEG ERRORS:", len(SEG_ERRORS))
        for e in SEG_ERRORS[:20]:
            print("  ", e)
        sys.exit(1)
    force = "--force" in sys.argv
    if os.path.exists(DB_PATH) and not force:
        print("数据库已存在，已跳过重建（保护后台修改）。需要重建请运行：python scripts/build_db.py --force")
        sys.exit(0)
    build_db()
    write_md()
    print("build ok")
    print("entries", len(LETTERS) + len(ROOTS) + len(AFFIXES), "words", len(WORD_RECORDS))
    no_family = [r["id"] for r in ROOTS if not family_words(r["id"])]
    no_family_a = [a["id"] for a in AFFIXES if not family_words(a["id"])]
    print("roots without words:", no_family)
    print("affixes without words:", no_family_a)
