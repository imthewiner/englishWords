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

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(BASE, "scripts"))
import research as research_service  # noqa: E402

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
    allowed = ("meaning_zh", "meaning_en", "origin_zh", "status", "uncertain")
    con = connect()
    row = con.execute("select id from entries where id=?", (entry_id,)).fetchone()
    if not row:
        con.close()
        raise HTTPException(404, "entry not found")
    fields = {k: v for k, v in body.items() if k in allowed}
    if not fields:
        con.close()
        raise HTTPException(400, "no editable fields")
    if "status" in fields and fields["status"] not in VALID_STATUS:
        con.close()
        raise HTTPException(400, "bad status")
    sets = ",".join(f"{k}=?" for k in fields)
    con.execute(f"update entries set {sets}, updated_at=? where id=?", (*fields.values(), now(), entry_id))
    log(con, "entry.update", entry_id, json.dumps(fields, ensure_ascii=False))
    con.commit()
    con.close()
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
