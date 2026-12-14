"""后台管理接口：信息源、探源记录、批量任务、概览。

默认仅监听 127.0.0.1；如需额外保护，可设置环境变量 ADMIN_TOKEN，
设置后所有 /api/admin/* 请求必须带 X-Admin-Token 头。
"""
from __future__ import annotations

import json
import os
import re
import sys
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Query

from backend.store import connect, entry_payload, evidence_url, research_payload, tier_label
from backend.graph_api import invalidate as invalidate_graph

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(BASE, "scripts"))
import research as research_service  # noqa: E402
from db_schema import GRAPH_RELS, ensure_graph_schema  # noqa: E402

def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def guard(x_admin_token: str | None = Header(default=None)):
    token = os.environ.get("ADMIN_TOKEN", "")
    if token and x_admin_token != token:
        raise HTTPException(401, "admin token required")


VALID_TIER = {"official", "academic", "community", "web"}
VALID_STATUS = {"published", "draft", "rejected"}


router = APIRouter(prefix="/api/admin", tags=["admin"], dependencies=[Depends(guard)])


def log(con, action: str, target: str, detail: str = "") -> None:
    con.execute(
        "INSERT INTO admin_log(action,target,detail,created_at) VALUES(?,?,?,?)",
        (action, target, detail[:1000], now()),
    )


# ---------------- 概览 ----------------
@router.get("/overview")
def overview():
    con = connect()
    types = {r["type"]: r["count"] for r in con.execute("select type,count(*) count from entries group by type")}
    research_status = {
        r["status"]: r["count"] for r in con.execute("select status,count(*) count from research group by status")
    }
    tiers = {r["tier"]: r["count"] for r in con.execute("select tier,count(*) count from evidence group by tier")}
    words = con.execute("select count(*) from words").fetchone()[0]
    sources = con.execute("select count(*) from evidence").fetchone()[0]
    drafts = con.execute("select count(*) from research").fetchone()[0]
    jobs = [dict(r) for r in con.execute("select * from research_jobs order by id desc limit 6")]
    logs = [dict(r) for r in con.execute("select * from admin_log order by id desc limit 12")]
    con.close()
    return {
        "entries": types,
        "words": words,
        "sources": sources,
        "research": drafts,
        "research_status": research_status,
        "tiers": tiers,
        "jobs": jobs,
        "logs": logs,
        "ai": research_service.ai_enabled(),
    }


# ---------------- 词源条目 ----------------
@router.get("/entries")
def admin_entries(
    type: str | None = None,
    status: str | None = None,
    q: str | None = None,
    limit: int = Query(500, le=2000),
):
    con = connect()
    sql = "select id,type,form,display,meaning_zh,meaning_en,language,etymon,uncertain,family_count,status,updated_at from entries where 1=1"
    args: list[Any] = []
    if type:
        sql += " and type=?"
        args.append(type)
    if status:
        sql += " and coalesce(status,'published')=?"
        args.append(status)
    if q:
        sql += " and (form like ? or meaning_zh like ? or etymon like ?)"
        args += [f"%{q}%"] * 3
    sql += " order by case type when 'letter' then 0 when 'root' then 1 when 'prefix' then 2 else 3 end, family_count desc, form limit ?"
    args.append(limit)
    rows = [dict(r) for r in con.execute(sql, args)]
    con.close()
    return rows


@router.patch("/entries/{entry_id}")
def patch_entry(entry_id: str, body: dict = Body(...)):
    allowed = (
        "meaning_zh",
        "meaning_en",
        "origin_zh",
        "status",
        "uncertain",
        "form",
        "display",
        "language",
        "language_en",
        "etymon",
    )
    con = connect()
    row = con.execute("select id, extra_json from entries where id=?", (entry_id,)).fetchone()
    if not row:
        con.close()
        raise HTTPException(404, "entry not found")
    fields = {k: v for k, v in body.items() if k in allowed}
    variants = body.get("variants", None)
    if not fields and variants is None:
        con.close()
        raise HTTPException(400, "no editable fields")
    if "status" in fields and fields["status"] not in VALID_STATUS:
        con.close()
        raise HTTPException(400, "bad status")
    if "form" in fields:
        form = str(fields["form"] or "").strip()
        if not form or len(form) > 64:
            con.close()
            raise HTTPException(400, "form 不能为空且不超过 64 字符")
        fields["form"] = form
    if "uncertain" in fields:
        fields["uncertain"] = 1 if fields["uncertain"] else 0
    if "type" in fields:
        fields.pop("type")
    if fields:
        sets = ",".join(f"{k}=?" for k in fields)
        con.execute(f"update entries set {sets}, updated_at=? where id=?", (*fields.values(), now(), entry_id))
    if isinstance(variants, list):
        extra = {}
        try:
            extra = json.loads(row["extra_json"] or "{}")
        except Exception:
            extra = {}
        if not isinstance(extra, dict):
            extra = {}
        clean = [str(v).strip() for v in variants if str(v).strip()][:24]
        extra["variants"] = clean
        con.execute(
            "update entries set extra_json=?, updated_at=? where id=?",
            (json.dumps(extra, ensure_ascii=False), now(), entry_id),
        )
        fields["variants"] = clean
    log(con, "entry.update", entry_id, json.dumps(fields, ensure_ascii=False))
    con.commit()
    con.close()
    invalidate_graph()
    return {"ok": True}


@router.post("/entries")
def create_entry(body: dict = Body(...)):
    """新增一个词素（字母 / 词根 / 前缀 / 后缀）。"""
    etype = str(body.get("type", "")).strip()
    if etype not in ("letter", "root", "prefix", "suffix"):
        raise HTTPException(400, "type 只能是 letter / root / prefix / suffix")
    form = str(body.get("form", "")).strip()
    if not form or len(form) > 64:
        raise HTTPException(400, "form 必填且不超过 64 字符")
    if not re.fullmatch(r"[A-Za-z][A-Za-z'\-\. ]{0,63}", form):
        raise HTTPException(400, "form 只允许英文字母、连字符、撇号与空格")
    raw_id = str(body.get("id", "")).strip() or form.lower()
    if etype == "letter":
        raw_id = raw_id.upper()[:2]
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9'\-\.]{0,63}", raw_id):
        raise HTTPException(400, "id 只允许英文字母、数字、连字符、撇号与点")
    con = connect()
    ensure_graph_schema(con)
    if con.execute("select 1 from entries where id=?", (raw_id,)).fetchone():
        con.close()
        raise HTTPException(409, f"id「{raw_id}」已存在，请换一个或直接编辑该条目")
    variants = body.get("variants")
    extra = {}
    if isinstance(variants, list):
        extra["variants"] = [str(v).strip() for v in variants if str(v).strip()][:24]
    con.execute(
        """INSERT INTO entries(id,type,form,display,meaning_zh,meaning_en,language,language_en,
                               etymon,origin_zh,chain_json,uncertain,extra_json,family_count,status,updated_at)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,0,'published',?)""",
        (
            raw_id,
            etype,
            form,
            str(body.get("display", "") or form),
            str(body.get("meaning_zh", "") or ""),
            str(body.get("meaning_en", "") or ""),
            str(body.get("language", "") or ""),
            str(body.get("language_en", "") or ""),
            str(body.get("etymon", "") or ""),
            str(body.get("origin_zh", "") or ""),
            json.dumps(body.get("chain") or [], ensure_ascii=False),
            1 if body.get("uncertain") else 0,
            json.dumps(extra, ensure_ascii=False) if extra else None,
            now(),
        ),
    )
    log(con, "entry.create", raw_id, f"{etype} {form}")
    con.commit()
    con.close()
    invalidate_graph()
    return {"ok": True, "id": raw_id}


@router.delete("/entries/{entry_id}")
def delete_entry(entry_id: str, force: int = Query(0)):
    """删除词素。被单词引用时必须 force=1，且会连带删除引用它的单词。"""
    con = connect()
    row = con.execute("select id,type,form from entries where id=?", (entry_id,)).fetchone()
    if not row:
        con.close()
        raise HTTPException(404, "entry not found")
    word_ids = [
        r[0]
        for r in con.execute("select distinct word_id from word_parts where morpheme_id=?", (entry_id,))
    ]
    edges = con.execute(
        "select count(*) from graph_edges where (src_kind='entry' and src_id=?) or (dst_kind='entry' and dst_id=?)",
        (entry_id, entry_id),
    ).fetchone()[0]
    if (word_ids or edges) and not force:
        con.close()
        raise HTTPException(
            409,
            f"该词素被 {len(word_ids)} 个单词使用、{edges} 条人工关系引用；确认后可用 force=1 连带删除",
        )
    if word_ids:
        marks = ",".join("?" * len(word_ids))
        orphan_mids = [
            r[0]
            for r in con.execute(
                f"select distinct morpheme_id from word_parts where word_id in ({marks})", word_ids
            )
        ]
        con.execute(f"delete from word_parts where word_id in ({marks})", word_ids)
        con.execute(f"delete from words where id in ({marks})", word_ids)
        _refresh_family(con, orphan_mids)
    con.execute("delete from word_parts where morpheme_id=?", (entry_id,))
    con.execute(
        "delete from graph_edges where (src_kind='entry' and src_id=?) or (dst_kind='entry' and dst_id=?)",
        (entry_id, entry_id),
    )
    con.execute("delete from evidence where entry_id=?", (entry_id,))
    con.execute("update book_sections set root_entry_id=NULL where root_entry_id=?", (entry_id,))
    con.execute("delete from entries where id=?", (entry_id,))
    log(con, "entry.delete", entry_id, f"{row['type']} {row['form']}，连带删除单词 {len(word_ids)} 个")
    con.commit()
    con.close()
    invalidate_graph()
    return {"ok": True, "removed_words": len(word_ids), "removed_edges": edges}


# ---------------- 单词与切分 ----------------

WORD_RE = re.compile(r"[a-z][a-z'\-]{0,60}")


def _validate_parts(con, parts: list) -> tuple[list[dict], str]:
    if not isinstance(parts, list) or not parts:
        raise HTTPException(400, "parts 不能为空")
    known = {
        r["id"]: r["type"]
        for r in con.execute("select id,type from entries where type in ('root','prefix','suffix','letter')")
    }
    out = []
    for i, p in enumerate(parts):
        surface = str((p or {}).get("surface", "")).strip()
        mid = str((p or {}).get("morpheme_id", "") or "").strip() or None
        if surface == "":
            raise HTTPException(400, "每个切分片段都要有 surface")
        if mid and mid not in known:
            raise HTTPException(400, f"词素「{mid}」不在库内，请先新增该词素")
        out.append({"surface": surface, "morpheme_id": mid, "type": known.get(mid, "link")})
    return out, "".join(p["surface"] for p in out)


def _save_parts(con, word_id: int, parts: list[dict]) -> None:
    con.execute("delete from word_parts where word_id=?", (word_id,))
    pos = 0
    for seq, p in enumerate(parts):
        con.execute(
            """INSERT INTO word_parts(word_id,seq,morpheme_id,surface,start_pos,end_pos,kind)
               VALUES(?,?,?,?,?,?,?)""",
            (word_id, seq, p["morpheme_id"], p["surface"], pos, pos + len(p["surface"]), p["type"]),
        )
        pos += len(p["surface"])


def _refresh_family(con, morpheme_ids) -> None:
    for mid in {m for m in morpheme_ids if m}:
        con.execute(
            "update entries set family_count=(select count(distinct word_id) from word_parts where morpheme_id=entries.id) where id=?",
            (mid,),
        )


@router.post("/words")
def create_word(body: dict = Body(...)):
    word = str(body.get("word", "")).strip().lower()
    if not WORD_RE.fullmatch(word):
        raise HTTPException(400, "只接受单个英文单词（小写字母，可含连字符/撇号）")
    root_id = str(body.get("root_id", "") or "").strip() or None
    con = connect()
    ensure_graph_schema(con)
    if con.execute("select 1 from words where word=?", (word,)).fetchone():
        con.close()
        raise HTTPException(409, f"单词「{word}」已存在")
    if root_id and not con.execute("select 1 from entries where id=?", (root_id,)).fetchone():
        con.close()
        raise HTTPException(400, f"词根「{root_id}」不存在")
    parts = None
    if body.get("parts"):
        parts, joined = _validate_parts(con, body["parts"])
        if joined.lower() != word:
            con.close()
            raise HTTPException(400, f"切分拼接为「{joined}」，与单词「{word}」不一致")
    cur = con.execute(
        """INSERT INTO words(word,pos,gloss_zh,root_id,status,source_url,added_by,updated_at)
           VALUES(?,?,?,?,'published',?,?,?)""",
        (
            word,
            str(body.get("pos", "") or ""),
            str(body.get("gloss_zh", "") or ""),
            root_id,
            str(body.get("source_url", "") or "") or None,
            "admin",
            now(),
        ),
    )
    word_id = cur.lastrowid
    if parts:
        _save_parts(con, word_id, parts)
        _refresh_family(con, [p["morpheme_id"] for p in parts])
    log(con, "word.create", f"words#{word_id}", word)
    con.commit()
    con.close()
    invalidate_graph()
    return {"ok": True, "id": word_id, "word": word}


@router.patch("/words/{word_id}")
def patch_word(word_id: int, body: dict = Body(...)):
    allowed = ("pos", "gloss_zh", "root_id", "status", "source_url")
    fields = {k: v for k, v in body.items() if k in allowed}
    if not fields:
        raise HTTPException(400, "no editable fields")
    if "status" in fields and fields["status"] not in VALID_STATUS:
        raise HTTPException(400, "bad status")
    con = connect()
    row = con.execute("select id,root_id from words where id=?", (word_id,)).fetchone()
    if not row:
        con.close()
        raise HTTPException(404, "word not found")
    if fields.get("root_id"):
        if not con.execute("select 1 from entries where id=?", (fields["root_id"],)).fetchone():
            con.close()
            raise HTTPException(400, f"词根「{fields['root_id']}」不存在")
    sets = ",".join(f"{k}=?" for k in fields)
    con.execute(f"update words set {sets}, updated_at=? where id=?", (*fields.values(), now(), word_id))
    log(con, "word.update", f"words#{word_id}", json.dumps(fields, ensure_ascii=False))
    con.commit()
    con.close()
    invalidate_graph()
    return {"ok": True}


@router.put("/words/{word_id}/parts")
def replace_parts(word_id: int, body: dict = Body(...)):
    """重写一个单词的构词切分（这是 word ↔ 词素 关系的增删方式）。"""
    con = connect()
    row = con.execute("select id,word from words where id=?", (word_id,)).fetchone()
    if not row:
        con.close()
        raise HTTPException(404, "word not found")
    old_ids = [
        r[0] for r in con.execute("select distinct morpheme_id from word_parts where word_id=?", (word_id,))
    ]
    parts, joined = _validate_parts(con, body.get("parts"))
    if joined.lower() != str(row["word"]).lower():
        con.close()
        raise HTTPException(400, f"切分拼接为「{joined}」，与单词「{row['word']}」不一致")
    _save_parts(con, word_id, parts)
    root_id = str(body.get("root_id", "") or "").strip() or None
    if root_id:
        if not con.execute("select 1 from entries where id=?", (root_id,)).fetchone():
            con.close()
            raise HTTPException(400, f"词根「{root_id}」不存在")
        con.execute("update words set root_id=?, updated_at=? where id=?", (root_id, now(), word_id))
    _refresh_family(con, old_ids + [p["morpheme_id"] for p in parts])
    log(con, "word.parts", f"words#{word_id}", json.dumps([p["surface"] for p in parts], ensure_ascii=False))
    con.commit()
    con.close()
    invalidate_graph()
    return {"ok": True, "parts": len(parts)}


@router.delete("/words/{word_id}")
def delete_word(word_id: int):
    con = connect()
    row = con.execute("select id,word from words where id=?", (word_id,)).fetchone()
    if not row:
        con.close()
        raise HTTPException(404, "word not found")
    mids = [
        r[0] for r in con.execute("select distinct morpheme_id from word_parts where word_id=?", (word_id,))
    ]
    con.execute("delete from word_parts where word_id=?", (word_id,))
    con.execute(
        "delete from graph_edges where (src_kind='word' and src_id=?) or (dst_kind='word' and dst_id=?)",
        (str(word_id), str(word_id)),
    )
    con.execute("delete from words where id=?", (word_id,))
    _refresh_family(con, mids)
    log(con, "word.delete", f"words#{word_id}", str(row["word"]))
    con.commit()
    con.close()
    invalidate_graph()
    return {"ok": True}


# ---------------- 人工关系（graph_edges） ----------------

@router.post("/graph/edges")
def create_graph_edge(body: dict = Body(...)):
    src_kind = str(body.get("src_kind", "")).strip()
    dst_kind = str(body.get("dst_kind", "")).strip()
    src_id = str(body.get("src_id", "")).strip()
    dst_id = str(body.get("dst_id", "")).strip()
    rel = str(body.get("rel", "")).strip()
    if src_kind not in ("entry", "word") or dst_kind not in ("entry", "word"):
        raise HTTPException(400, "src_kind / dst_kind 只能是 entry 或 word")
    if not src_id or not dst_id:
        raise HTTPException(400, "src_id / dst_id 必填")
    if src_kind == dst_kind and src_id == dst_id:
        raise HTTPException(400, "不能连到自己")
    if rel not in GRAPH_RELS:
        raise HTTPException(400, f"rel 只能是 {', '.join(GRAPH_RELS)}")
    con = connect()
    ensure_graph_schema(con)

    def exists(kind, ident):
        if kind == "entry":
            return bool(con.execute("select 1 from entries where id=?", (ident,)).fetchone())
        return bool(con.execute("select 1 from words where id=?", (int(ident),)).fetchone()) if ident.isdigit() else False

    if not exists(src_kind, src_id) or not exists(dst_kind, dst_id):
        con.close()
        raise HTTPException(404, "关系一端指向的节点不存在")
    dup = con.execute(
        """select id from graph_edges where src_kind=? and src_id=? and dst_kind=? and dst_id=? and rel=?""",
        (src_kind, src_id, dst_kind, dst_id, rel),
    ).fetchone()
    if dup:
        con.close()
        raise HTTPException(409, f"这条关系已存在（id={dup['id']}）")
    cur = con.execute(
        """INSERT INTO graph_edges(src_kind,src_id,dst_kind,dst_id,rel,label,note,weight,directed,
                                   created_by,created_at,updated_at)
           VALUES(?,?,?,?,?,?,?,?,?,'admin',?,?)""",
        (
            src_kind,
            src_id,
            dst_kind,
            dst_id,
            rel,
            str(body.get("label", "") or "")[:120] or None,
            str(body.get("note", "") or "")[:600] or None,
            float(body.get("weight", 1) or 1),
            1 if body.get("directed") else 0,
            now(),
            now(),
        ),
    )
    log(con, "graph.edge.create", f"edge#{cur.lastrowid}", f"{src_kind}:{src_id} -{rel}-> {dst_kind}:{dst_id}")
    con.commit()
    edge_id = cur.lastrowid
    con.close()
    invalidate_graph()
    return {"ok": True, "id": edge_id}


@router.patch("/graph/edges/{edge_id}")
def patch_graph_edge(edge_id: int, body: dict = Body(...)):
    allowed = ("label", "note", "weight", "rel")
    fields = {k: v for k, v in body.items() if k in allowed}
    if not fields:
        raise HTTPException(400, "no editable fields")
    if "rel" in fields and fields["rel"] not in GRAPH_RELS:
        raise HTTPException(400, f"rel 只能是 {', '.join(GRAPH_RELS)}")
    con = connect()
    if not con.execute("select 1 from graph_edges where id=?", (edge_id,)).fetchone():
        con.close()
        raise HTTPException(404, "edge not found")
    sets = ",".join(f"{k}=?" for k in fields)
    con.execute(f"update graph_edges set {sets}, updated_at=? where id=?", (*fields.values(), now(), edge_id))
    log(con, "graph.edge.update", f"edge#{edge_id}", json.dumps(fields, ensure_ascii=False))
    con.commit()
    con.close()
    invalidate_graph()
    return {"ok": True}


@router.delete("/graph/edges/{edge_id}")
def delete_graph_edge(edge_id: int):
    con = connect()
    row = con.execute("select * from graph_edges where id=?", (edge_id,)).fetchone()
    if not row:
        con.close()
        raise HTTPException(404, "edge not found")
    con.execute("delete from graph_edges where id=?", (edge_id,))
    log(con, "graph.edge.delete", f"edge#{edge_id}", f"{row['src_kind']}:{row['src_id']} {row['rel']} {row['dst_kind']}:{row['dst_id']}")
    con.commit()
    con.close()
    invalidate_graph()
    return {"ok": True}


# ---------------- 信息源 ----------------
@router.get("/sources")
def list_sources(
    q: str | None = None,
    tier: str | None = None,
    status: str | None = None,
    entry_id: str | None = None,
    limit: int = Query(500, le=2000),
):
    con = connect()
    sql = """
      select ev.id, ev.entry_id, e.form as entry_form, e.type as entry_type,
             ev.label, ev.site, ev.page, ev.url, ev.quote, ev.retrieved_at,
             ev.tier, ev.status, ev.note, ev.added_by, ev.updated_at
      from evidence ev left join entries e on e.id = ev.entry_id where 1=1
    """
    args: list[Any] = []
    if entry_id:
        sql += " and ev.entry_id=?"
        args.append(entry_id)
    if tier:
        sql += " and ev.tier=?"
        args.append(tier)
    if status:
        sql += " and coalesce(ev.status,'published')=?"
        args.append(status)
    if q:
        sql += " and (ev.label like ? or ev.quote like ? or ev.site like ? or ev.entry_id like ?)"
        args += [f"%{q}%"] * 4
    sql += " order by ev.id desc limit ?"
    args.append(limit)
    rows = [dict(r) for r in con.execute(sql, args)]
    for r in rows:
        r["link"] = evidence_url(r["site"], r["page"], r["url"])
        r["tier_label"] = tier_label(r["tier"])
    con.close()
    return rows


@router.post("/sources")
def create_source(body: dict = Body(...)):
    entry_id = str(body.get("entry_id", "")).strip()
    site = str(body.get("site", "")).strip()
    page = str(body.get("page", "")).strip()
    if not entry_id or not site or not page:
        raise HTTPException(400, "entry_id / site / page required")
    con = connect()
    if not con.execute("select id from entries where id=?", (entry_id,)).fetchone():
        con.close()
        raise HTTPException(404, "entry not found")
    url = str(body.get("url", "")).strip() or None
    tier = str(body.get("tier", "web"))
    status = str(body.get("status", "published"))
    if tier not in VALID_TIER:
        con.close()
        raise HTTPException(400, "bad tier")
    if status not in VALID_STATUS:
        con.close()
        raise HTTPException(400, "bad status")
    cur = con.execute(
        """INSERT INTO evidence(entry_id,label,site,page,quote,retrieved_at,url,tier,status,note,added_by,updated_at)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            entry_id,
            str(body.get("label", "后台录入")),
            site,
            page,
            str(body.get("quote", "")),
            str(body.get("retrieved_at", now())),
            url,
            tier,
            status,
            str(body.get("note", "")),
            "admin",
            now(),
        ),
    )
    log(con, "source.create", f"evidence#{cur.lastrowid}", f"{entry_id} {site}/{page}")
    con.commit()
    rid = cur.lastrowid
    con.close()
    return {"ok": True, "id": rid}


@router.patch("/sources/{source_id}")
def patch_source(source_id: int, body: dict = Body(...)):
    allowed = ("label", "site", "page", "url", "quote", "tier", "status", "note")
    fields = {k: v for k, v in body.items() if k in allowed}
    if not fields:
        raise HTTPException(400, "no editable fields")
    if "tier" in fields and fields["tier"] not in VALID_TIER:
        raise HTTPException(400, "bad tier")
    if "status" in fields and fields["status"] not in VALID_STATUS:
        raise HTTPException(400, "bad status")
    con = connect()
    if not con.execute("select id from evidence where id=?", (source_id,)).fetchone():
        con.close()
        raise HTTPException(404, "source not found")
    sets = ",".join(f"{k}=?" for k in fields)
    con.execute(f"update evidence set {sets}, updated_at=? where id=?", (*fields.values(), now(), source_id))
    log(con, "source.update", f"evidence#{source_id}", json.dumps(fields, ensure_ascii=False))
    con.commit()
    con.close()
    return {"ok": True}


@router.delete("/sources/{source_id}")
def delete_source(source_id: int):
    con = connect()
    row = con.execute("select entry_id,site,page from evidence where id=?", (source_id,)).fetchone()
    if not row:
        con.close()
        raise HTTPException(404, "source not found")
    con.execute("delete from evidence where id=?", (source_id,))
    log(con, "source.delete", f"evidence#{source_id}", f"{row['entry_id']} {row['site']}/{row['page']}")
    con.commit()
    con.close()
    return {"ok": True}


# ---------------- 探源记录 ----------------
@router.get("/research")
def list_research(
    status: str | None = None,
    q: str | None = None,
    limit: int = Query(300, le=1000),
):
    con = connect()
    sql = """select id,word,pos,gloss_zh,source_site,source_page,source_tier,source_label,
             root_id,confidence,status,note,created_at,updated_at from research where 1=1"""
    args: list[Any] = []
    if status:
        sql += " and status=?"
        args.append(status)
    if q:
        sql += " and (word like ? or gloss_zh like ? or etymology_en like ?)"
        args += [f"%{q}%"] * 3
    sql += " order by id desc limit ?"
    args.append(limit)
    rows = [dict(r) for r in con.execute(sql, args)]
    for r in rows:
        r["source_link"] = evidence_url(r["source_site"], r["source_page"])
        r["tier_label"] = tier_label(r["source_tier"])
    con.close()
    return rows


@router.get("/research/{rid}")
def get_research(rid: int):
    con = connect()
    row = con.execute("select * from research where id=?", (rid,)).fetchone()
    con.close()
    if not row:
        raise HTTPException(404, "research not found")
    return research_payload(row)


@router.patch("/research/{rid}")
def patch_research(rid: int, body: dict = Body(...)):
    allowed = ("pos", "gloss_zh", "etymology_zh", "summary_zh", "note", "root_id", "confidence", "status")
    fields = {k: v for k, v in body.items() if k in allowed}
    if "status" in fields and fields["status"] not in ("draft", "published", "rejected"):
        raise HTTPException(400, "bad status")
    if not fields:
        raise HTTPException(400, "no editable fields")
    con = connect()
    if not con.execute("select id from research where id=?", (rid,)).fetchone():
        con.close()
        raise HTTPException(404, "research not found")
    sets = ",".join(f"{k}=?" for k in fields)
    con.execute(f"update research set {sets}, updated_at=? where id=?", (*fields.values(), now(), rid))
    log(con, "research.update", f"research#{rid}", json.dumps(fields, ensure_ascii=False))
    con.commit()
    con.close()
    return {"ok": True}


def _publish(con, rec) -> dict:
    parts = json.loads(rec["morphemes_json"] or "[]")
    word = rec["word"].lower()
    if not parts:
        return {"published": False, "added": False, "reason": "没有可用的词素切分，只能保留为网络探源记录"}
    if "".join(str(p.get("surface", "")) for p in parts).lower() != word:
        return {"published": False, "added": False, "reason": "词素切分无法还原单词，拒绝入库"}

    root_ids = [p.get("id") for p in parts if p.get("id")]
    known = {
        r["id"]: r["type"] for r in con.execute("select id,type from entries where type in ('root','prefix','suffix')")
    }
    if any(mid not in known for mid in root_ids):
        return {"published": False, "added": False, "reason": "切分里含库外词素，先补词素再发布"}
    root_id = rec["root_id"]
    if root_id not in known or known.get(root_id) != "root":
        roots = [p["id"] for p in parts if p.get("id") and known.get(p["id"]) == "root"]
        root_id = max(roots, key=lambda i: len([p for p in parts if p.get("id") == i][0]["surface"])) if roots else None
    if not root_id:
        return {"published": True, "added": False, "reason": "未匹配到库内词根，仅作为网络探源公开，不进入词族"}

    # 硬门：anchor_ok=1 才可发布（维护者 2026-12-01 授权）。
    # anchor_ok 由 scripts/evidence_gate.py --apply 计算。
    try:
        anchor_ok = int(rec["anchor_ok"] or 0)
    except (KeyError, IndexError, TypeError):
        anchor_ok = 0
    if not anchor_ok:
        return {"published": False, "added": False, "reason": "词根未在原文锚定（anchor_ok=0），保持草稿"}

    old = con.execute("select id from words where word=?", (word,)).fetchone()
    if old:
        wid = old["id"]
    else:
        cur = con.execute(
            """INSERT INTO words(word,pos,gloss_zh,root_id,status,source_url,added_by,updated_at)
               VALUES(?,?,?,?,?,?,?,?)""",
            (word, rec["pos"] or "", rec["gloss_zh"] or "", root_id, "published", rec["source_url"], "research", now()),
        )
        wid = cur.lastrowid
        pos = 0
        for seq, p in enumerate(parts):
            mid = p.get("id")
            surface = p.get("surface", "")
            con.execute(
                """INSERT INTO word_parts(word_id,seq,morpheme_id,surface,start_pos,end_pos,kind)
                   VALUES(?,?,?,?,?,?,?)""",
                (wid, seq, mid, surface, pos, pos + len(surface), known.get(mid, "link") if mid else "link"),
            )
            pos += len(surface)
    for mid in {p.get("id") for p in parts if p.get("id")}:
        con.execute(
            "update entries set family_count=(select count(distinct word_id) from word_parts where morpheme_id=entries.id) where id=?",
            (mid,),
        )
    con.execute("update research set status='published', root_id=?, updated_at=? where id=?", (root_id, now(), rec["id"]))
    log(con, "research.publish", f"research#{rec['id']}", f"{word} -> words#{wid}")
    return {"published": True, "added": not bool(old), "word_id": wid, "root_id": root_id}


@router.post("/research/{rid}/publish")
def publish_research(rid: int):
    con = connect()
    rec = con.execute("select * from research where id=?", (rid,)).fetchone()
    if not rec:
        con.close()
        raise HTTPException(404, "research not found")
    result = _publish(con, rec)
    con.commit()
    con.close()
    return result


@router.post("/research/{rid}/retry")
def retry_research(rid: int):
    con = connect()
    rec = con.execute("select word from research where id=?", (rid,)).fetchone()
    if not rec:
        con.close()
        raise HTTPException(404, "research not found")
    cur = con.execute(
        "INSERT INTO research_jobs(kind,query,total,done,failed,status,message,created_at) VALUES(?,?,?,?,?,?,?,?)",
        ("retry", rec["word"], 1, 0, 0, "running", "", now()),
    )
    con.commit()
    job_id = cur.lastrowid
    con.close()
    research_service.start_batch(str(job_id), [rec["word"]])
    return {"ok": True, "job_id": job_id}


# ---------------- 批量拓展 ----------------
@router.post("/expand")
def expand(body: dict = Body(...)):
    raw = body.get("words", "")
    if isinstance(raw, list):
        raw = "\n".join(str(x) for x in raw)
    words = [w for w in re.split(r"[,;\s]+", str(raw)) if w]
    single = str(body.get("word", "")).strip()
    if single:
        words.insert(0, single)
    words = list(dict.fromkeys(w.lower().strip(".,;:!?") for w in words if w.strip()))
    words = [w for w in words if w.isalpha()]
    if not words:
        raise HTTPException(400, "no valid words")
    if len(words) > 200:
        raise HTTPException(400, "一次最多 200 个单词")

    con = connect()
    existing = {r["word"] for r in con.execute("select word from words")}
    todo = [w for w in words if w not in existing]
    skipped = len(words) - len(todo)
    if not todo:
        con.close()
        return {"ok": True, "job_id": None, "skipped": skipped, "message": "这些词已在库中"}
    cur = con.execute(
        "INSERT INTO research_jobs(kind,query,total,done,failed,status,message,created_at) VALUES(?,?,?,?,?,?,?,?)",
        ("batch" if len(todo) > 1 else "single", todo[0] if len(todo) == 1 else f"{len(todo)} 个单词", len(todo), 0, 0, "running", "", now()),
    )
    con.commit()
    job_id = cur.lastrowid
    con.close()
    research_service.start_batch(str(job_id), todo, use_ai=bool(body.get("use_ai", True)))
    return {"ok": True, "job_id": job_id, "total": len(todo), "skipped": skipped}


@router.get("/jobs")
def jobs(limit: int = 30):
    con = connect()
    rows = [dict(r) for r in con.execute("select * from research_jobs order by id desc limit ?", (limit,))]
    con.close()
    return rows


@router.get("/jobs/{job_id}")
def job(job_id: int):
    con = connect()
    row = con.execute("select * from research_jobs where id=?", (job_id,)).fetchone()
    con.close()
    if not row:
        raise HTTPException(404, "job not found")
    return dict(row)


@router.get("/log")
def admin_log(limit: int = 100):
    con = connect()
    rows = [dict(r) for r in con.execute("select * from admin_log order by id desc limit ?", (limit,))]
    con.close()
    return rows


@router.get("/catalog")
def catalog():
    """后台用来选择词素/词根的目录。"""
    con = connect()
    rows = [
        dict(r)
        for r in con.execute("select id,type,form,display,meaning_zh,family_count from entries order by type,family_count desc")
    ]
    con.close()
    return rows


@router.get("/entry/{entry_id}/detail")
def admin_entry_detail(entry_id: str):
    con = connect()
    row = con.execute("select * from entries where id=?", (entry_id,)).fetchone()
    if not row:
        con.close()
        raise HTTPException(404, "entry not found")
    d = entry_payload(row)
    d["evidence"] = [
        dict(r)
        for r in con.execute(
            """select id,label,site,page,url,quote,retrieved_at,tier,status,note,added_by,updated_at
               from evidence where entry_id=? order by id""",
            (entry_id,),
        )
    ]
    for ev in d["evidence"]:
        ev["link"] = evidence_url(ev["site"], ev["page"], ev["url"])
        ev["tier_label"] = tier_label(ev["tier"])
    con.close()
    return d
