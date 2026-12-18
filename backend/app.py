"""
Etymology Knowledge Base — FastAPI backend.

只读 SQLite，前端完全静态，二者通过 JSON API 通信。
启动：uvicorn backend.app:app --reload --port 8000
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
from datetime import datetime
from typing import Any

from fastapi import Body, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse

from backend.store import evidence_url, research_payload, tier_label

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH = os.path.join(BASE, "data", "db", "etymology.db")
sys.path.insert(0, os.path.join(BASE, "scripts"))
import research as research_service  # noqa: E402
from db_schema import ensure_graph_schema  # noqa: E402

app = FastAPI(title="Etymology KB API", version="1.0", docs_url="/api/docs", openapi_url="/api/openapi.json")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


def db() -> sqlite3.Connection:
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    return con


@app.on_event("startup")
def _startup_schema() -> None:
    """关系图谱的人工关系表与索引（幂等）。"""
    con = sqlite3.connect(DB_PATH)
    try:
        ensure_graph_schema(con)
    finally:
        con.close()


def row_to_entry(row: sqlite3.Row, with_family: bool = False) -> dict[str, Any]:
    d = dict(row)
    d["chain"] = json.loads(d.pop("chain_json") or "[]")
    extra = json.loads(d.pop("extra_json") or "{}")
    d["extra"] = extra
    d["variants"] = extra.get("variants", [])
    if with_family:
        d["evidence"] = []
        d["words"] = []
    return d


def fetch_evidence(con: sqlite3.Connection, entry_id: str) -> list[dict[str, Any]]:
    rows = con.execute(
        """SELECT id, label, site, page, url, quote, retrieved_at, tier, status, note, added_by, updated_at
           FROM evidence WHERE entry_id=? AND coalesce(status,'published')='published' ORDER BY id""",
        (entry_id,),
    ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["link"] = evidence_url(d["site"], d["page"], d.get("url"))
        d["tier_label"] = tier_label(d.get("tier", ""))
        out.append(d)
    return out


def fetch_words_for(con: sqlite3.Connection, entry_id: str) -> list[dict[str, Any]]:
    rows = con.execute(
        """
        SELECT w.id, w.word, w.pos, w.gloss_zh, w.root_id
        FROM words w JOIN word_parts p ON p.word_id = w.id
        WHERE p.morpheme_id = ?
        GROUP BY w.id
        ORDER BY (w.root_id = ?) DESC, length(w.word), w.word
        """,
        (entry_id, entry_id),
    ).fetchall()
    return [word_payload(con, r) for r in rows]


def word_payload(con: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
    parts = con.execute(
        """
        SELECT p.surface, p.start_pos, p.end_pos, p.kind, p.morpheme_id,
               e.type, e.display, e.meaning_zh, e.form
        FROM word_parts p LEFT JOIN entries e ON e.id = p.morpheme_id
        WHERE p.word_id = ? ORDER BY p.seq
        """,
        (row["id"],),
    ).fetchall()
    return {
        "word": row["word"],
        "pos": row["pos"],
        "gloss": row["gloss_zh"],
        "root": row["root_id"],
        "parts": [dict(p) for p in parts],
    }


@app.get("/api/meta")
def meta():
    con = db()
    types = {r["type"]: r["count"] for r in con.execute("select type, count(*) as count from entries group by type")}
    langs = [
        dict(r)
        for r in con.execute(
            "select language, count(*) as count from entries where type='root' group by language order by count desc"
        )
    ]
    total_words = con.execute("select count(*) from words").fetchone()[0]
    evidence = con.execute("select count(*) from evidence").fetchone()[0]
    research_count = con.execute("select count(*) from research").fetchone()[0]
    con.close()
    return {
        "letters": types.get("letter", 0),
        "roots": types.get("root", 0),
        "prefixes": types.get("prefix", 0),
        "suffixes": types.get("suffix", 0),
        "words": total_words,
        "evidence": evidence,
        "research": research_count,
        "ai": research_service.ai_enabled(),
        "languages": langs,
        "title": "英语词源图谱",
        "subtitle": "从字母到词根，从词根到单词",
    }


@app.get("/api/letters")
def letters():
    con = db()
    rows = con.execute("select * from entries where type='letter' order by id").fetchall()
    out = []
    for r in rows:
        d = row_to_entry(r)
        d["roots"] = [
            dict(x)
            for x in con.execute(
                "select id, form, meaning_zh, family_count from entries where type='root' and lower(form) like ? order by family_count desc limit 6",
                (d["form"].lower() + "%",),
            )
        ]
        out.append(d)
    con.close()
    return out


@app.get("/api/entries")
def entries(type: str | None = None, lang: str | None = None, q: str | None = None, limit: int = 500):
    con = db()
    sql = "select * from entries where 1=1"
    args: list[Any] = []
    if type:
        sql += " and type in (%s)" % ",".join("?" * len(type.split(",")))
        args += type.split(",")
    if lang:
        sql += " and language like ?"
        args.append(lang + "%")
    if q:
        sql += " and (form like ? or meaning_zh like ? or origin_zh like ? or etymon like ?)"
        args += [f"%{q}%"] * 4
    sql += " order by case type when 'root' then 0 when 'prefix' then 1 when 'suffix' then 2 else 3 end, family_count desc, form"
    sql += " limit ?"
    args.append(min(limit, 1000))
    rows = con.execute(sql, args).fetchall()
    out = [row_to_entry(r) for r in rows]
    con.close()
    return out


@app.get("/api/entry/{entry_id}")
def entry(entry_id: str):
    con = db()
    row = con.execute("select * from entries where id=?", (entry_id,)).fetchone()
    if not row:
        con.close()
        raise HTTPException(404, "entry not found")
    d = row_to_entry(row)
    d["evidence"] = fetch_evidence(con, entry_id)
    d["words"] = fetch_words_for(con, entry_id)

    if d["type"] == "letter":
        d["roots"] = [
            dict(x)
            for x in con.execute(
                "select id, form, meaning_zh, family_count from entries where type='root' and lower(form) like ? order by family_count desc limit 8",
                (d["form"].lower() + "%",),
            )
        ]

    # 共同出现的词素伙伴：用于“继续拓展”
    partners = con.execute(
        """
        SELECT e.id, e.type, e.display, e.meaning_zh, count(*) as co
        FROM word_parts p1
        JOIN word_parts p2 ON p2.word_id = p1.word_id AND p2.morpheme_id != p1.morpheme_id
        JOIN entries e ON e.id = p2.morpheme_id
        WHERE p1.morpheme_id = ? AND e.type in ('prefix','suffix','root')
        GROUP BY e.id ORDER BY co DESC, e.family_count DESC LIMIT 10
        """,
        (entry_id,),
    ).fetchall()
    d["partners"] = [dict(p) for p in partners]
    con.close()
    return d


@app.get("/api/words")
def words(q: str | None = None, root: str | None = None, morpheme: str | None = None, limit: int = 300):
    con = db()
    sql = """
        select distinct w.id, w.word, w.pos, w.gloss_zh, w.root_id
        from words w %s
        where 1=1
    """
    join = "JOIN word_parts p ON p.word_id = w.id" if morpheme else ""
    args: list[Any] = []
    if morpheme:
        sql += " and p.morpheme_id = ?"
        args.append(morpheme)
    if root:
        sql += " and w.root_id = ?"
        args.append(root)
    if q:
        sql += " and (w.word like ? or w.gloss_zh like ?)"
        args += [f"%{q}%"] * 2
    sql += " order by length(w.word) limit ?"
    args.append(limit)
    rows = con.execute(sql % join, args).fetchall()
    out = [word_payload(con, r) for r in rows]
    con.close()
    return out


@app.get("/api/word/{word}")
def word(word: str):
    con = db()
    row = con.execute("select id, word, pos, gloss_zh, root_id from words where word=?", (word,)).fetchone()
    if not row:
        con.close()
        raise HTTPException(404, "word not found")
    payload = word_payload(con, row)
    # 同族：共享任一实义词素
    family = con.execute(
        """
        SELECT DISTINCT w.id, w.word, w.pos, w.gloss_zh, w.root_id
        FROM words w JOIN word_parts p ON p.word_id = w.id
        WHERE w.id != ? AND p.morpheme_id IN (
          SELECT morpheme_id FROM word_parts WHERE word_id=? AND morpheme_id IS NOT NULL
        )
        ORDER BY (w.root_id = ?) DESC, length(w.word)
        LIMIT 24
        """,
        (row["id"], row["id"], row["root_id"]),
    ).fetchall()
    payload["family"] = [word_payload(con, r) for r in family]
    con.close()
    return payload


@app.get("/api/search")
def search(q: str = Query(..., min_length=1)):
    con = db()
    like = f"%{q}%"
    entries_ = con.execute(
        "select id, type, form, display, meaning_zh, family_count from entries where form like ? or meaning_zh like ? or etymon like ? order by family_count desc limit 12",
        (like, like, like),
    ).fetchall()
    words_ = con.execute(
        "select word, pos, gloss_zh, root_id from words where word like ? or gloss_zh like ? order by length(word) limit 12",
        (like, like),
    ).fetchall()
    con.close()
    return {"entries": [dict(r) for r in entries_], "words": [dict(r) for r in words_]}


@app.get("/api/lookup/{word}")
def lookup(word: str):
    """公开探源入口：先查正式词库，再查探源草稿；都没有则返回 null。"""
    w = word.strip().lower()
    con = db()
    row = con.execute("select id, word, pos, gloss_zh, root_id from words where word=?", (w,)).fetchone()
    if row:
        payload = word_payload(con, row)
        con.close()
        return {"in_db": True, "query": w, "word": payload}
    rr = con.execute("select * from research where word=?", (w,)).fetchone()
    con.close()
    if rr:
        return {"in_db": False, "query": w, "research": research_payload(rr)}
    return {"in_db": False, "query": w, "research": None, "ai": research_service.ai_enabled()}


@app.post("/api/research/word")
def trigger_research(body: dict = Body(...)):
    """为库外单词启动一次后台探源，返回 job_id 供前端轮询。"""
    import re

    w = str(body.get("word", "")).strip().lower()
    if not re.fullmatch(r"[a-z][a-z'\-]{0,40}", w):
        raise HTTPException(400, "只接受单个英文单词")
    con = db()
    if con.execute("select 1 from words where word=?", (w,)).fetchone():
        con.close()
        return {"status": "in_db", "word": w}
    rr = con.execute("select * from research where word=?", (w,)).fetchone()
    if rr:
        con.close()
        return {"status": "exists", "word": w, "research": research_payload(rr)}
    running = con.execute(
        "select id from research_jobs where query=? and status='running' order by id desc limit 1", (w,)
    ).fetchone()
    if running:
        con.close()
        return {"status": "running", "word": w, "job_id": running["id"]}
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    cur = con.execute(
        "INSERT INTO research_jobs(kind,query,total,done,failed,status,message,created_at) VALUES(?,?,?,?,?,?,?,?)",
        ("single", w, 1, 0, 0, "running", "", now_str),
    )
    con.commit()
    job_id = cur.lastrowid
    con.close()
    research_service.start_batch(str(job_id), [w], use_ai=bool(body.get("use_ai", True)))
    return {"status": "running", "word": w, "job_id": job_id}


@app.get("/api/books")
def books():
    """词霸天下语料：书目列表。"""
    con = db()
    rows = con.execute(
        "SELECT id, slug, series, title, pages, section_count, word_count, imported_at"
        " FROM books ORDER BY id"
    ).fetchall()
    con.close()
    return [dict(r) for r in rows]


@app.get("/api/book/{slug}")
def book(slug: str):
    """书目详情 + 词根节清单。"""
    con = db()
    row = con.execute(
        "SELECT id, slug, series, title, pdf_file, pages, section_count, word_count, imported_at"
        " FROM books WHERE slug=?", (slug,)
    ).fetchone()
    if not row:
        con.close()
        raise HTTPException(404, "book not found")
    d = dict(row)
    secs = con.execute(
        "SELECT no, title, root_entry_id, forms_json, meaning_zh, page, word_count"
        " FROM book_sections WHERE book_id=? ORDER BY no", (d["id"],)
    ).fetchall()
    out = []
    for s in secs:
        item = dict(s)
        item["forms"] = json.loads(item.pop("forms_json") or "[]")
        out.append(item)
    d["sections"] = out
    con.close()
    return d


@app.get("/api/book/{slug}/section/{no}")
def book_section(slug: str, no: int):
    """单节：词根词源、引申与全部词条（默写/背诵用）。"""
    con = db()
    bk = con.execute("SELECT id, slug, title FROM books WHERE slug=?", (slug,)).fetchone()
    if not bk:
        con.close()
        raise HTTPException(404, "book not found")
    sec = con.execute(
        "SELECT id, no, title, root_entry_id, forms_json, meaning_zh, page, etymology_zh, extension_zh, word_count"
        " FROM book_sections WHERE book_id=? AND no=?", (bk["id"], no)
    ).fetchone()
    if not sec:
        con.close()
        raise HTTPException(404, "section not found")
    d = dict(sec)
    d["forms"] = json.loads(d.pop("forms_json") or "[]")
    d["book"] = {"slug": bk["slug"], "title": bk["title"]}
    d["root"] = None
    if d["root_entry_id"]:
        r = con.execute(
            "SELECT id, type, form, display, meaning_zh, origin_zh, language, family_count"
            " FROM entries WHERE id=?", (d["root_entry_id"],)
        ).fetchone()
        if r:
            d["root"] = dict(r)
    words_ = con.execute(
        "SELECT ord, word, ipa, gloss_zh, pos_json, freq_rank, tags_json, notes_json, page,"
        "       word_id, match_type, root_surface, root_start, root_end"
        " FROM book_words WHERE section_id=? ORDER BY ord", (d["id"],)
    ).fetchall()
    out = []
    for w in words_:
        item = dict(w)
        item["pos"] = json.loads(item.pop("pos_json") or "[]")
        item["tags"] = json.loads(item.pop("tags_json") or "[]")
        item["notes"] = json.loads(item.pop("notes_json") or "[]")
        out.append(item)
    d["words"] = out
    con.close()
    return d


@app.get("/api/book-search")
def book_search(q: str = Query(..., min_length=1), limit: int = 80):
    """在词霸天下语料内搜单词与释义。"""
    con = db()
    like = f"%{q}%"
    rows = con.execute(
        "SELECT bw.word, bw.ipa, bw.gloss_zh, bw.freq_rank, b.slug, bs.no, bs.title AS section_title"
        " FROM book_words bw"
        " JOIN book_sections bs ON bs.id = bw.section_id"
        " JOIN books b ON b.id = bw.book_id"
        " WHERE bw.word LIKE ? OR bw.gloss_zh LIKE ?"
        " GROUP BY bw.word, bs.id"
        " ORDER BY length(bw.word), bw.word LIMIT ?",
        (like, like, min(limit, 300)),
    ).fetchall()
    con.close()
    return [dict(r) for r in rows]


@app.get("/api/health")
def health():
    return {"ok": True, "db": os.path.exists(DB_PATH)}


@app.get("/graph")
@app.get("/graph/{rest:path}")
def graph_deeplink(rest: str = "") -> RedirectResponse:
    """路径式深链（/graph、/graph/word/transfer）转到 hash 路由，免吃 404。"""
    suffix = f"/{rest}" if rest else ""
    return RedirectResponse(f"/#/graph{suffix}", status_code=302)


from backend.admin_api import router as admin_router
from backend.graph_api import router as graph_router

app.include_router(admin_router)
app.include_router(graph_router)

# 前端为纯静态文件，可由同一进程顺带托管（也可独立部署到任意静态服务器）。
FRONTEND = os.path.join(BASE, "frontend")
if os.path.isdir(FRONTEND):
    from fastapi.staticfiles import StaticFiles

    app.mount("/", StaticFiles(directory=FRONTEND, html=True), name="frontend")
