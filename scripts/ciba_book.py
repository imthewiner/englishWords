"""词霸天下 PDF 语料：抽取、校验、入库。

用法：
  python scripts/ciba_book.py extract   # PDF -> MD / JSON / manifest
  python scripts/ciba_book.py verify    # MD 与 PDF 正文逐字符比对
  python scripts/ciba_book.py import    # 建 book_* 表并导入词根、单词、关联
  python scripts/ciba_book.py report    # 打印导入后的库内统计

PDF 目录可用 --pdf-dir 覆盖，默认 E:\\...\\词霸天下 文档。
数据落在 data/book/ciba/：md/、json/、manifest.json、import-report.json。
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import shutil
import sqlite3
import sys
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH = os.path.join(ROOT, "data", "db", "etymology.db")
OUT_DIR = os.path.join(ROOT, "data", "book", "ciba")
MD_DIR = os.path.join(OUT_DIR, "md")
JSON_DIR = os.path.join(OUT_DIR, "json")
MANIFEST = os.path.join(OUT_DIR, "manifest.json")
REPORT = os.path.join(OUT_DIR, "import-report.json")
CACHE_DIR = os.path.join(ROOT, "_work", "pdf_cache")
DEFAULT_PDF_DIR = r"E:\002 存档文件\002 叠加存档\004 文档资料\001学习资料\002知识学习\003英语\001词霸天下\词霸天下 文档"

POS_WORDS = {"n", "vt", "vi", "v", "adj", "adv", "prep", "conj", "pron", "num", "int", "art", "abbr", "aux"}
POS_RE = r"(?:^|\s)(n|vt|vi|v|adj|adv|prep|conj|pron|num|int|art|abbr)\."
HDR = re.compile(r"^(\d{1,3})\.\s*(-[^\n]{1,90})$")
WORD = re.compile(r"^([A-Za-z][A-Za-z'’\-\.]*(?:[ \-][A-Za-z'’\-\.]+)*)\s*(\[[^\]]*\]|［[^］]*］)\s*(.*)$")
VARIANT = re.compile(r"-([A-Za-z()（）]{2,24})-")


def is_cjk(s: str) -> bool:
    return bool(re.search(r"[\u4e00-\u9fff]", s))


def clean_ipa(x: str) -> str:
    x = x.strip()
    x = re.sub(r"^\[+", "", x)
    x = re.sub(r"\]+$", "", x)
    return x.strip("［］")


def word_line(s: str):
    m = WORD.match(s)
    if not m:
        return None
    word = m.group(1).strip()
    ipa = clean_ipa(m.group(2))
    if word.lower().strip(".") in POS_WORDS:
        return None
    if is_cjk(ipa):
        return None
    return m


def expand_form(raw: str) -> list[str]:
    # 顺序必须确定：全拼在前、去括号简写在後；否则 set 迭代序随机，root_id 会漂
    raw = raw.lower().replace("（", "(").replace("）", ")")
    full = re.sub(r"[()]", "", raw)
    alt = re.sub(r"\([^)]*\)", "", raw)
    out = [full]
    if alt and alt not in out:
        out.append(alt)
    return [f for f in out if f]


def title_variants(title: str) -> list[str]:
    found = [x for m in VARIANT.finditer(title) for x in expand_form(m.group(1))]
    if not found:
        for part in re.split(r"\s*=\s*", title):
            part = re.sub(r"（[^）]*）|\([^)]*\)", "", part).strip().strip("-")
            part = re.sub(r"^to\s+", "", part, flags=re.I)
            part = re.sub(r"[^A-Za-z].*$", "", part)
            if part:
                found.append(part.lower())
    seen, out = set(), []
    for f in found:
        if len(f) >= 2 and f not in seen:
            seen.add(f)
            out.append(f)
    return out


def title_meaning(title: str) -> str:
    matches = list(VARIANT.finditer(title))
    rest = title[matches[-1].end():] if matches else re.sub(r"^[\-\sA-Za-z=()（）]+", "", title)
    rest = re.sub(r"^[\s\-=()（）]+", "", rest)
    return rest.strip()


def normalize(text: str) -> str:
    return re.sub(r"\s+", "", text)


def sha256_file(path: str) -> str:
    size = os.path.getsize(path)
    for _ in range(3):
        h = hashlib.sha256()
        total = 0
        with open(path, "rb") as fp:
            while True:
                chunk = fp.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                h.update(chunk)
        if total == size:
            return h.hexdigest()
    raise SystemExit("读取不完整：%s" % path)


def _page_count(path: str) -> int:
    import fitz

    try:
        doc = fitz.open(path)
    except Exception:
        return 0
    try:
        return doc.page_count
    finally:
        doc.close()


def local_copy(path: str, cache_dir: str = CACHE_DIR, tries: int = 5) -> str:
    """复制到本地缓存并校验可解析，返回副本路径。

    E: 盘偶发读不全：文件大小对得上但 MuPDF 只能解析出 0/1 页。
    故校验不看哈希，看「大小相同 且 页数 > 0」，失败即重拷贝。
    """
    import time

    os.makedirs(cache_dir, exist_ok=True)
    size = os.path.getsize(path)
    cached = os.path.join(cache_dir, os.path.basename(path))
    if os.path.isfile(cached) and os.path.getsize(cached) == size and _page_count(cached) > 0:
        return cached
    part = cached + ".part"
    for i in range(1, tries + 1):
        if os.path.exists(part):
            os.remove(part)
        shutil.copy2(path, part)
        ok = os.path.getsize(part) == size and _page_count(part) > 0
        if ok:
            os.replace(part, cached)
            return cached
        print("  复制校验失败，重试 %d/%d：%s" % (i, tries, path), file=sys.stderr)
        time.sleep(3)
    raise SystemExit("复制或解析失败（已重试 %d 次）：%s" % (tries, path))


def read_pdf(path: str) -> tuple[list[str], list[int], int]:
    import fitz

    doc = fitz.open(local_copy(path))
    try:
        lines: list[str] = []
        pgof: list[int] = []
        for pi, pg in enumerate(doc, 1):
            for ln in pg.get_text().split("\n"):
                s = ln.strip()
                if not s:
                    continue
                if re.fullmatch(r"宋老师(母语级|终极)词汇(完美|速记).*", s):
                    continue
                if re.fullmatch(r"\d+\s*/\s*\d+", s):
                    continue
                lines.append(s)
                pgof.append(pi)
        pages = doc.page_count
    finally:
        doc.close()
    return lines, pgof, pages


def parse_book(pdf: str) -> dict:
    lines, pgof, pages = read_pdf(pdf)
    secs = []
    for i, s in enumerate(lines):
        m = HDR.match(s)
        if m and "[" not in s:
            nxt = " ".join(lines[i + 1:i + 5])
            if "【词源】" in nxt or "【引申】" in nxt:
                secs.append((i, int(m.group(1)), m.group(2).strip()))
    first = secs[0][0] if secs else len(lines)
    cover = lines[:first]

    blocks = []
    for k, (i, num, title) in enumerate(secs):
        end = secs[k + 1][0] if k + 1 < len(secs) else len(lines)
        tj = i + 1
        extra = []
        while tj < end:
            s = lines[tj]
            if s.startswith("【词源】") or s.startswith("【引申】") or word_line(s):
                break
            extra.append(s)
            tj += 1
        if extra:
            title = title + " " + " ".join(extra)

        ety, ext, words = [], [], []
        cur, cur_page, mode = None, None, None
        for j in range(tj, end):
            s = lines[j]
            if s.startswith("【词源】"):
                if cur:
                    words.append((cur, cur_page))
                cur = None
                mode = "ety"
                ety.append(s[4:].strip())
                continue
            if s.startswith("【引申】"):
                if cur:
                    words.append((cur, cur_page))
                cur = None
                mode = "ext"
                ext.append(s[4:].strip())
                continue
            if word_line(s):
                if cur:
                    words.append((cur, cur_page))
                cur, cur_page, mode = s, pgof[j], "word"
                continue
            if mode == "ety":
                if ety:
                    ety[-1] += s
                else:
                    ety.append(s)
            elif mode == "ext":
                if ext:
                    ext[-1] += s
                else:
                    ext.append(s)
            elif cur:
                cur = cur + " " + s
        if cur:
            words.append((cur, cur_page))

        recs = []
        for s, pno in words:
            m = WORD.match(s)
            if not m:
                continue
            word = m.group(1).strip()
            ipa = clean_ipa(m.group(2))
            rest = re.sub(r"^\]+", "", m.group(3).strip()).strip()
            freq = re.search(r"【词频([^】]*)】", rest)
            tags = re.findall(r"【([BXM]\d+M\d+)】", rest)
            notes = re.findall(r"【((?!词频)[^】]{1,40})】", rest)
            notes = [x for x in notes if not re.fullmatch(r"[BXM]\d+M\d+", x)]
            gloss = re.sub(r"【[^】]*】", "", rest).strip()
            freq_raw = freq.group(1).strip() if freq else None
            freq_rank = None
            if freq_raw:
                fm = re.search(r"\d+", freq_raw)
                if fm:
                    freq_rank = int(fm.group(0))
            recs.append({
                "word": word,
                "ipa": ipa,
                "gloss": gloss,
                "pos": re.findall(POS_RE, gloss),
                "notes": notes,
                "freq_raw": freq_raw,
                "freq_rank": freq_rank,
                "tags": tags,
                "page": pno,
                "raw": s,
            })
        blocks.append({
            "no": num,
            "title": title,
            "forms": title_variants(title),
            "meaning": title_meaning(title),
            "page": pgof[i],
            "etymology": "".join(ety),
            "extension": "".join(ext),
            "words": recs,
        })
    return {"pages": pages, "cover": cover, "sections": blocks}


TITLE_KEEP = [
    re.compile(r"^(母语级|终极)词汇速记"),
    re.compile(r"^第\s*\d+\s*[期季]"),
    re.compile(r"^（第\s*\d+\s*讲）$"),
    re.compile(r"^【学生版】$"),
]


def tidy(s: str) -> str:
    s = re.sub(r"第\s*(\d+)\s*([期季])", r"第\1\2", s)
    s = re.sub(r"\s*（第\s*(\d+)\s*讲）", r"（第\1讲）", s)
    s = re.sub(r"第(\d+)期\s*(入门|进阶)", r"第\1期 \2", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def book_meta(name: str, data: dict) -> dict:
    cover = data["cover"]
    ult = any("终极词汇速记" in s for s in cover[:16])
    series = "宋老师终极词汇速记系列" if ult else "宋老师词霸天下系列"
    parts = []
    for s in cover[:16]:
        if s.startswith("宋老师"):
            continue
        if any(p.match(s) for p in TITLE_KEEP):
            parts.append(tidy(s))
    if not parts:
        parts = [tidy(s) for s in cover[:3]]
    elif not re.match(r"^(母语级|终极)词汇速记", parts[0]):
        parts.insert(0, "母语级词汇速记")
    title = " ".join(parts)
    return {"series": series, "title": title or series}


def write_md(name: str, data: dict, path: str) -> None:
    meta = book_meta(name, data)
    out = ["---",
           "source: %s.pdf" % name,
           "title: %s" % meta["title"],
           "pages: %d" % data["pages"],
           "sections: %d" % len(data["sections"]),
           "words: %d" % sum(len(s["words"]) for s in data["sections"]),
           "---", "",
           "# %s" % meta["title"], "",
           "> 正文按 PDF 逐行还原；跨行断开的词条已合并为一行，页眉与页码已去除。", ""]
    if data["cover"]:
        out.append("## 封面 / 目录")
        out.append("")
        out.extend(data["cover"])
        out.append("")
    for b in data["sections"]:
        out.append("<!-- page: %d -->" % b["page"])
        out.append("")
        out.append("## %d. %s" % (b["no"], b["title"]))
        out.append("")
        if b["etymology"]:
            out.append("**【词源】** " + b["etymology"])
            out.append("")
        if b["extension"]:
            out.append("**【引申】** " + b["extension"])
            out.append("")
        for w in b["words"]:
            out.append(w["raw"])
        out.append("")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(out))


def cmd_extract(args) -> None:
    pdf_dir = args.pdf_dir
    os.makedirs(MD_DIR, exist_ok=True)
    os.makedirs(JSON_DIR, exist_ok=True)
    manifest = []
    pdfs = sorted(f for f in os.listdir(pdf_dir) if f.lower().endswith(".pdf"))
    for f in pdfs:
        src = os.path.join(pdf_dir, f)
        slug = "ciba-" + os.path.splitext(f)[0]
        data = parse_book(src)
        meta = book_meta(slug, data)
        write_md(slug, data, os.path.join(MD_DIR, slug + ".md"))
        with open(os.path.join(JSON_DIR, slug + ".json"), "w", encoding="utf-8") as fp:
            json.dump(data, fp, ensure_ascii=False, indent=1)
        manifest.append({
            "slug": slug,
            "pdf": src,
            "pdf_sha256": sha256_file(local_copy(src)),
            "series": meta["series"],
            "title": meta["title"],
            "pages": data["pages"],
            "sections": len(data["sections"]),
            "words": sum(len(s["words"]) for s in data["sections"]),
            "md": os.path.relpath(os.path.join(MD_DIR, slug + ".md"), ROOT),
            "json": os.path.relpath(os.path.join(JSON_DIR, slug + ".json"), ROOT),
        })
        print("%s  pages=%d sections=%d words=%d" % (slug, data["pages"], len(data["sections"]),
                                                     sum(len(s["words"]) for s in data["sections"])))
    with open(MANIFEST, "w", encoding="utf-8") as fp:
        json.dump(manifest, fp, ensure_ascii=False, indent=1)
    print("manifest:", MANIFEST)


def cmd_verify(args) -> None:
    manifest = json.load(open(MANIFEST, encoding="utf-8"))
    all_ok = True
    for item in manifest:
        data = json.load(open(os.path.join(ROOT, item["json"]), encoding="utf-8"))
        lines, _, _ = read_pdf(item["pdf"])
        start = 0
        for i, s in enumerate(lines):
            if re.match(r"^\d{1,3}\.\s*-", s) and ("【词源】" in " ".join(lines[i + 1:i + 5]) or
                                                  "【引申】" in " ".join(lines[i + 1:i + 5])):
                start = i
                break
        src = normalize("".join(lines[start:]))
        md = open(os.path.join(ROOT, item["md"]), encoding="utf-8").read()
        idx = re.search(r"^## \d+\.", md, re.M)
        body = md[idx.start():] if idx else md
        body = re.sub(r"(?m)^<!-- page: \d+ -->\n?", "", body)
        body = re.sub(r"(?m)^## ", "", body)
        body = body.replace("**【词源】** ", "【词源】").replace("**【引申】** ", "【引申】")
        ok = src == normalize(body)
        all_ok = all_ok and ok
        print("%s  %s  src=%d md=%d" % (item["slug"], "MATCH" if ok else "DIFF", len(src), len(normalize(body))))
    if not all_ok:
        raise SystemExit(1)


SCHEMA = """
CREATE TABLE IF NOT EXISTS books(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  slug TEXT UNIQUE NOT NULL,
  series TEXT,
  title TEXT,
  pdf_file TEXT,
  pdf_sha256 TEXT,
  md_file TEXT,
  pages INTEGER,
  section_count INTEGER,
  word_count INTEGER,
  imported_at TEXT
);
CREATE TABLE IF NOT EXISTS book_sections(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  book_id INTEGER NOT NULL,
  no INTEGER NOT NULL,
  title TEXT,
  root_entry_id TEXT,
  forms_json TEXT,
  meaning_zh TEXT,
  page INTEGER,
  etymology_zh TEXT,
  extension_zh TEXT,
  word_count INTEGER DEFAULT 0,
  UNIQUE(book_id, no)
);
CREATE TABLE IF NOT EXISTS book_words(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  book_id INTEGER NOT NULL,
  section_id INTEGER NOT NULL,
  ord INTEGER NOT NULL,
  word TEXT NOT NULL,
  ipa TEXT,
  gloss_zh TEXT,
  pos_json TEXT,
  freq_rank INTEGER,
  freq_raw TEXT,
  tags_json TEXT,
  notes_json TEXT,
  page INTEGER,
  raw_line TEXT,
  word_id INTEGER,
  match_type TEXT,
  root_surface TEXT,
  root_start INTEGER,
  root_end INTEGER
);
CREATE INDEX IF NOT EXISTS ix_book_words_word ON book_words(word);
CREATE INDEX IF NOT EXISTS ix_book_words_section ON book_words(section_id);
CREATE INDEX IF NOT EXISTS ix_book_sections_root ON book_sections(root_entry_id);
CREATE INDEX IF NOT EXISTS ix_book_words_freq ON book_words(freq_rank);
"""


def guess_language(text: str) -> str | None:
    has_greek = "希腊" in text
    has_latin = "拉丁" in text
    if has_greek and not has_latin:
        return "希腊语"
    if has_latin and not has_greek:
        return "拉丁语"
    return None


CJK_RE = re.compile(r"[\u4e00-\u9fff]")


def cjk_sig(text: str) -> set[str]:
    return set(CJK_RE.findall(text or ""))


def meaning_compatible(a: str, b: str) -> bool:
    """义项相容：一方为空即视为可复用；否则须有共同汉字。"""
    sa, sb = cjk_sig(a), cjk_sig(b)
    if not sa or not sb:
        return True
    return bool(sa & sb)


def resolve_roots(datasets: list[dict], existing: dict[str, tuple[str, str]]) -> dict[tuple[int, str], str]:
    """算出「(节号, 主形式) → 词根 id」。

    同一词根在多册重讲时（终极版 17–75 与第 2 期同号），主形式相同即视为同一词根，
    共用 id；同号但主形式不同（41 -cept- 拿 / 77 -capit- 头）是两个词根。

    选 id 顺序：
    1. 库里已有、type='root'、义项相容的变体（保住既有词族，避免 vis/vid、circ/cycl 两个 id）；
    2. 库里没有的形式 → 新建词根；
    3. 该形式已被词缀占用（helic、di、sur、scape）→ 用 `<form>.root`，不把词缀改成词根。
    """
    groups: dict[tuple[int, str], dict] = {}
    order: list[tuple[int, str]] = []
    for data in datasets:
        for b in data["sections"]:
            if not b["forms"]:
                continue
            key = (b["no"], b["forms"][0])
            g = groups.get(key)
            if g is None:
                groups[key] = {"forms": list(b["forms"]), "meanings": [b["meaning"]]}
                order.append(key)
            else:
                for f in b["forms"]:
                    if f not in g["forms"]:
                        g["forms"].append(f)
                if b["meaning"] not in g["meanings"]:
                    g["meanings"].append(b["meaning"])

    claimed: dict[str, tuple[int, str]] = {}
    canonical: dict[tuple[int, str], str] = {}
    for key in order:
        g = groups[key]
        mean = " ".join(g["meanings"])
        picked = None
        for f in g["forms"]:
            if f in claimed:
                continue
            meta = existing.get(f)
            if meta and meta[0] == "root" and meaning_compatible(meta[1], mean):
                picked = f
                break
        if picked is None:
            picked = next((f for f in g["forms"] if f not in claimed and f not in existing), None)
        if picked is None:
            base = next((f for f in g["forms"] if f not in claimed), g["forms"][0])
            picked, i = "%s.root" % base, 2
            while picked in existing or picked in claimed:
                picked = "%s.root%d" % (base, i)
                i += 1
        canonical[key] = picked
        claimed[picked] = key
    return canonical


def cmd_import(args) -> None:
    manifest = json.load(open(MANIFEST, encoding="utf-8"))
    os.makedirs(os.path.join(ROOT, "_work", "backup"), exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = os.path.join(ROOT, "_work", "backup", "etymology-before-ciba-%s.db" % stamp)
    shutil.copy2(DB_PATH, backup)
    if os.path.getsize(backup) < 1000000:
        raise SystemExit("备份失败：%s" % backup)
    print("backup:", backup)

    con = sqlite3.connect(DB_PATH)
    con.executescript(SCHEMA)
    now = datetime.now().isoformat(timespec="seconds")
    stats = {"new_root_entries": 0, "filled_root_fields": 0, "new_words": 0,
             "filled_word_fields": 0, "new_word_parts": 0, "book_words": 0, "skipped": 0}
    word_cache: dict[str, int] = {}

    datasets = [json.load(open(os.path.join(ROOT, item["json"]), encoding="utf-8")) for item in manifest]

    # 词根 id 全批复用判定：见 resolve_roots 的注释
    existing = {r[0]: (r[1], r[2] or "") for r in con.execute("SELECT id, type, meaning_zh FROM entries")}
    canonical = resolve_roots(datasets, existing)

    for item, data in zip(manifest, datasets):
        con.execute("DELETE FROM book_words WHERE book_id IN (SELECT id FROM books WHERE slug=?)", (item["slug"],))
        con.execute("DELETE FROM book_sections WHERE book_id IN (SELECT id FROM books WHERE slug=?)", (item["slug"],))
        con.execute("DELETE FROM books WHERE slug=?", (item["slug"],))
        cur = con.execute(
            "INSERT INTO books(slug,series,title,pdf_file,pdf_sha256,md_file,pages,section_count,word_count,imported_at)"
            " VALUES(?,?,?,?,?,?,?,?,?,?)",
            (item["slug"], item["series"], item["title"], item["pdf"], item["pdf_sha256"], item["md"],
             item["pages"], item["sections"], item["words"], now))
        book_id = cur.lastrowid

        for b in data["sections"]:
            forms = b["forms"]
            root_id = canonical.get((b["no"], forms[0])) if forms else None
            vm = VARIANT.search(b["title"])
            display = "-%s-" % vm.group(1) if vm else ("-%s-" % root_id if root_id else None)
            row = con.execute("SELECT id,type,meaning_zh,origin_zh,display,extra_json FROM entries WHERE id=?",
                              (root_id,)).fetchone() if root_id else None
            if row is None and root_id:
                con.execute(
                    "INSERT INTO entries(id,type,form,display,meaning_zh,origin_zh,language,status,updated_at,extra_json)"
                    " VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (root_id, "root", root_id, display, b["meaning"], b["etymology"],
                     guess_language(b["etymology"]), "published", now,
                     json.dumps({"variants": forms, "book": item["slug"], "book_no": b["no"]}, ensure_ascii=False)))
                stats["new_root_entries"] += 1
            elif row is not None:
                fields = {}
                if not (row[2] or "").strip() and b["meaning"]:
                    fields["meaning_zh"] = b["meaning"]
                if not (row[3] or "").strip() and b["etymology"]:
                    fields["origin_zh"] = b["etymology"]
                if not (row[4] or "").strip() and display:
                    fields["display"] = display
                if fields:
                    sets = ", ".join("%s=?" % k for k in fields)
                    con.execute("UPDATE entries SET %s, updated_at=? WHERE id=?" % sets,
                                list(fields.values()) + [now, root_id])
                    stats["filled_root_fields"] += 1

            sec = con.execute(
                "INSERT INTO book_sections(book_id,no,title,root_entry_id,forms_json,meaning_zh,page,etymology_zh,extension_zh,word_count)"
                " VALUES(?,?,?,?,?,?,?,?,?,?)",
                (book_id, b["no"], b["title"], root_id, json.dumps(forms, ensure_ascii=False), b["meaning"],
                 b["page"], b["etymology"], b["extension"], len(b["words"])))
            sec_id = sec.lastrowid

            for i, w in enumerate(b["words"]):
                stats["book_words"] += 1
                word = w["word"]
                word_id = word_cache.get(word)
                if word_id is None:
                    wr = con.execute("SELECT id,gloss_zh,pos,root_id FROM words WHERE word=?", (word,)).fetchone()
                    if wr:
                        word_id = wr[0]
                        fields = {}
                        if not (wr[1] or "").strip() and w["gloss"]:
                            fields["gloss_zh"] = w["gloss"]
                        if not (wr[2] or "").strip() and w["pos"]:
                            fields["pos"] = " ".join(w["pos"])
                        if not (wr[3] or "").strip() and root_id:
                            fields["root_id"] = root_id
                        if fields:
                            sets = ", ".join("%s=?" % k for k in fields)
                            con.execute("UPDATE words SET %s, updated_at=? WHERE id=?" % sets,
                                        list(fields.values()) + [now, word_id])
                            stats["filled_word_fields"] += 1
                    else:
                        ins = con.execute(
                            "INSERT INTO words(word,pos,gloss_zh,root_id,status,source_url,added_by,updated_at)"
                            " VALUES(?,?,?,?,?,?,?,?)",
                            (word, " ".join(w["pos"]), w["gloss"], root_id, "published",
                             "book:%s#%s" % (item["slug"], b["no"]), "ciba", now))
                        word_id = ins.lastrowid
                        stats["new_words"] += 1
                    word_cache[word] = word_id

                surface = start = end = None
                match_type = "assimilated"
                nw = word.lower()
                for f in forms:
                    k = nw.find(f)
                    if k >= 0:
                        surface, start, end, match_type = nw[k:k + len(f)], k, k + len(f), "literal"
                        break

                # 仅给新词或尚无拆分的词补根部件，已有拆分一字不动
                nparts = con.execute("SELECT COUNT(*) FROM word_parts WHERE word_id=?", (word_id,)).fetchone()[0]
                if nparts == 0 and root_id:
                    con.execute(
                        "INSERT OR IGNORE INTO word_parts(word_id,seq,morpheme_id,surface,start_pos,end_pos,kind)"
                        " VALUES(?,0,?,?,?,?,'root')",
                        (word_id, root_id, surface or word, start, end))
                    stats["new_word_parts"] += 1

                con.execute(
                    "INSERT INTO book_words(book_id,section_id,ord,word,ipa,gloss_zh,pos_json,freq_rank,freq_raw,"
                    "tags_json,notes_json,page,raw_line,word_id,match_type,root_surface,root_start,root_end)"
                    " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (book_id, sec_id, i, word, w["ipa"], w["gloss"], json.dumps(w["pos"], ensure_ascii=False),
                     w["freq_rank"], w["freq_raw"], json.dumps(w["tags"], ensure_ascii=False),
                     json.dumps(w["notes"], ensure_ascii=False), w["page"], w["raw"], word_id,
                     match_type, surface, start, end))
        con.commit()
        print("%s imported" % item["slug"])

    # 词根词族数只补 0，不动既有统计
    con.execute("""
        UPDATE entries SET family_count = (
            SELECT COUNT(*) FROM book_words bw JOIN book_sections bs ON bs.id=bw.section_id
            WHERE bs.root_entry_id = entries.id)
        WHERE type='root' AND (family_count IS NULL OR family_count=0)
          AND id IN (SELECT DISTINCT root_entry_id FROM book_sections WHERE root_entry_id IS NOT NULL)
    """)
    con.commit()
    stats["books"] = con.execute("SELECT COUNT(*) FROM books").fetchone()[0]
    stats["sections"] = con.execute("SELECT COUNT(*) FROM book_sections").fetchone()[0]
    stats["db_book_words"] = con.execute("SELECT COUNT(*) FROM book_words").fetchone()[0]
    stats["literal_positions"] = con.execute("SELECT COUNT(*) FROM book_words WHERE match_type='literal'").fetchone()[0]
    with open(REPORT, "w", encoding="utf-8") as fp:
        json.dump(stats, fp, ensure_ascii=False, indent=1)
    print(json.dumps(stats, ensure_ascii=False, indent=1))
    con.close()


def cmd_report(args) -> None:
    con = sqlite3.connect(DB_PATH)
    print("books:", con.execute("SELECT COUNT(*) FROM books").fetchone()[0])
    print("sections:", con.execute("SELECT COUNT(*) FROM book_sections").fetchone()[0])
    print("book_words:", con.execute("SELECT COUNT(*) FROM book_words").fetchone()[0])
    print("unique words:", con.execute("SELECT COUNT(DISTINCT word) FROM book_words").fetchone()[0])
    print("linked to words:", con.execute("SELECT COUNT(*) FROM book_words WHERE word_id IS NOT NULL").fetchone()[0])
    print("no gloss:", con.execute("SELECT COUNT(*) FROM book_words WHERE gloss_zh IS NULL OR gloss_zh=''").fetchone()[0])
    print("no freq:", con.execute("SELECT COUNT(*) FROM book_words WHERE freq_rank IS NULL").fetchone()[0])
    print("literal root:", con.execute("SELECT COUNT(*) FROM book_words WHERE match_type='literal'").fetchone()[0])
    for r in con.execute("SELECT slug,title,pages,section_count,word_count FROM books ORDER BY slug"):
        print(" ", r)
    con.close()


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("extract")
    e.add_argument("--pdf-dir", default=DEFAULT_PDF_DIR)
    e.set_defaults(func=cmd_extract)
    v = sub.add_parser("verify")
    v.set_defaults(func=cmd_verify)
    i = sub.add_parser("import")
    i.set_defaults(func=cmd_import)
    r = sub.add_parser("report")
    r.set_defaults(func=cmd_report)
    args = ap.parse_args()
    if hasattr(sys.stdout, "buffer"):
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    args.func(args)


if __name__ == "__main__":
    main()
