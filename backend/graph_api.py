"""关系图谱接口：词素 ↔ 单词 的局部子图、节点详情与检索。

数据边界（与项目「不编造」原则一致）：
- 构词关系（word_parts）由数据派生，只读，不在 graph_edges 里重复存。
- 变体关系来自 entries.extra_json.variants；共现关系由同词共现统计得出。
- 人工关系存 graph_edges，界面上与派生关系分开显示，并标注「人工」。

只读接口带进程内缓存；后台写操作调用 invalidate() 使缓存失效。
"""
from __future__ import annotations

import os
import sys
import time
from typing import Any

from fastapi import APIRouter, HTTPException, Query

from backend.store import connect, evidence_url, loads, tier_label

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(BASE, "scripts"))
from db_schema import GRAPH_RELS  # noqa: E402

router = APIRouter(prefix="/api/graph", tags=["graph"])

MAX_NODES = 320
MAX_PARTS_PER_ENTRY = 60
CACHE_TTL = 180.0

REL_LABELS = {
    "part": "构词",
    "partner": "常一起构词",
    "sibling": "同族",
    "variant": "变体 / 同源",
    "cognate": "同源词",
    "derived": "派生",
    "contrast": "对照",
    "related": "相关",
    "custom": "自定义",
}

ENTRY_COLS = (
    "id,type,form,display,meaning_zh,meaning_en,language,etymon,origin_zh,"
    "chain_json,uncertain,family_count,status,extra_json"
)

_cache: dict[str, tuple[float, Any]] = {}
_version = 0


# ---------------- 缓存 ----------------

def invalidate() -> None:
    """任何写操作后调用：版本号自增并清空缓存。"""
    global _version
    _version += 1
    _cache.clear()


def version() -> int:
    return _version


def _cached(key: str, factory):
    hit = _cache.get(key)
    now = time.time()
    if hit and now - hit[0] < CACHE_TTL:
        return hit[1]
    value = factory()
    if len(_cache) > 500:
        _cache.clear()
    _cache[key] = (now, value)
    return value


# ---------------- 行 → 节点 ----------------

def _clip(text: str | None, limit: int) -> str:
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    return text[:limit].rstrip() + "…"


def _chain(row) -> list[str]:
    raw = loads(row["chain_json"], [])
    out = []
    for item in raw if isinstance(raw, list) else []:
        if isinstance(item, dict):
            form = str(item.get("form") or "").strip()
            stage = str(item.get("stage") or "").strip()
            out.append(f"{stage} {form}".strip())
        else:
            out.append(str(item))
    return out[:8]


def _variants(row) -> list[str]:
    extra = loads(row["extra_json"], {})
    out = []
    for v in extra.get("variants", []) if isinstance(extra, dict) else []:
        v = str(v or "").strip()
        if v:
            out.append(v)
    return out[:12]


def entry_node(row, origin_chars: int = 240) -> dict[str, Any]:
    return {
        "key": f"entry:{row['id']}",
        "kind": "entry",
        "id": row["id"],
        "type": row["type"],
        "label": row["display"] or row["form"],
        "form": row["form"],
        "display": row["display"] or "",
        "meaning": row["meaning_zh"] or "",
        "meaning_en": row["meaning_en"] or "",
        "language": row["language"] or "",
        "etymon": row["etymon"] or "",
        "family": row["family_count"] or 0,
        "origin": _clip(row["origin_zh"], origin_chars),
        "chain": _chain(row),
        "variants": _variants(row),
        "uncertain": bool(row["uncertain"]),
        "status": row["status"] or "published",
    }


def word_node(row, parts: list[dict]) -> dict[str, Any]:
    return {
        "key": f"word:{row['id']}",
        "kind": "word",
        "id": str(row["id"]),
        "type": "word",
        "label": row["word"],
        "form": row["word"],
        "meaning": row["gloss_zh"] or "",
        "pos": row["pos"] or "",
        "root": row["root_id"] or "",
        "parts": [
            {
                "s": p["surface"],
                "id": p["morpheme_id"],
                "t": p["type"] or p["kind"] or "",
                "m": p["meaning_zh"] or "",
            }
            for p in parts
        ],
    }


def _edge(source: str, target: str, rel: str, **kw) -> dict[str, Any]:
    return {
        "key": f"{source}|{target}|{rel}" if not kw.get("id") else f"manual:{kw['id']}",
        "id": kw.get("id"),
        "source": source,
        "target": target,
        "rel": rel,
        "label": kw.get("label") or REL_LABELS.get(rel, rel),
        "weight": kw.get("weight", 1),
        "manual": bool(kw.get("manual")),
        "note": kw.get("note") or "",
    }


# ---------------- 查询 ----------------

def get_entry(con, entry_id: str):
    return con.execute(f"select {ENTRY_COLS} from entries where id=?", (str(entry_id),)).fetchone()


def get_word(con, ident: str):
    ident = str(ident)
    if ident.isdigit():
        return con.execute(
            "select id,word,pos,gloss_zh,root_id from words where id=?", (int(ident),)
        ).fetchone()
    return con.execute(
        "select id,word,pos,gloss_zh,root_id from words where word=?", (ident.lower(),)
    ).fetchone()


def entry_words(con, entry_id: str, limit: int):
    return con.execute(
        """
        select w.id,w.word,w.pos,w.gloss_zh,w.root_id
        from words w join word_parts p on p.word_id = w.id
        where p.morpheme_id = ?
        group by w.id
        order by (w.root_id = ?) desc, length(w.word), w.word
        limit ?
        """,
        (entry_id, entry_id, limit),
    ).fetchall()


def entry_words_total(con, entry_id: str) -> int:
    """按 word_parts 实测（entries.family_count 可能滞后）。"""
    return int(
        con.execute(
            "select count(distinct word_id) from word_parts where morpheme_id=?", (entry_id,)
        ).fetchone()[0]
    )


def entries_by_ids(con, ids) -> dict[str, Any]:
    ids = [str(i) for i in dict.fromkeys(ids) if i]
    if not ids:
        return {}
    marks = ",".join("?" * len(ids))
    rows = con.execute(f"select {ENTRY_COLS} from entries where id in ({marks})", ids).fetchall()
    return {r["id"]: r for r in rows}


PARTNER_SQL = """
    select e.id, e.type, e.display, e.meaning_zh, count(*) as co
    from word_parts p1
    join word_parts p2 on p2.word_id = p1.word_id and p2.morpheme_id != p1.morpheme_id
    join entries e on e.id = p2.morpheme_id
    where p1.morpheme_id = ?
    group by e.id
    order by co desc, e.family_count desc
    limit ?
"""


def entry_partners(con, entry_id: str, limit: int):
    return con.execute(PARTNER_SQL, (entry_id, limit)).fetchall()


def parts_by_word(con, word_ids: list[int]) -> dict[int, list[dict]]:
    if not word_ids:
        return {}
    marks = ",".join("?" * len(word_ids))
    rows = con.execute(
        f"""
        select p.word_id, p.seq, p.surface, p.start_pos, p.end_pos, p.kind, p.morpheme_id,
               e.type, e.display, e.meaning_zh
        from word_parts p left join entries e on e.id = p.morpheme_id
        where p.word_id in ({marks})
        order by p.word_id, p.seq
        """,
        word_ids,
    ).fetchall()
    out: dict[int, list[dict]] = {}
    for r in rows:
        out.setdefault(r["word_id"], []).append(dict(r))
    return out


def sibling_words(con, word_row, limit: int):
    return con.execute(
        """
        select w.id, w.word, w.pos, w.gloss_zh, w.root_id, count(*) as shared
        from words w join word_parts p on p.word_id = w.id
        where w.id != ? and p.morpheme_id in (
          select morpheme_id from word_parts where word_id = ? and morpheme_id is not null
        )
        group by w.id
        order by shared desc, (w.root_id = ?) desc, length(w.word)
        limit ?
        """,
        (word_row["id"], word_row["id"], word_row["root_id"], limit),
    ).fetchall()


def manual_edges_for(con, keys: list[str]) -> list[dict]:
    if not keys:
        return []
    marks = ",".join("?" * len(keys))
    rows = con.execute(
        f"""
        select * from graph_edges
        where (src_kind || ':' || src_id) in ({marks})
           or (dst_kind || ':' || dst_id) in ({marks})
        order by id
        """,
        keys + keys,
    ).fetchall()
    out = []
    for r in rows:
        e = _edge(
            f"{r['src_kind']}:{r['src_id']}",
            f"{r['dst_kind']}:{r['dst_id']}",
            r["rel"],
            id=r["id"],
            label=r["label"],
            note=r["note"],
            weight=r["weight"],
            manual=True,
        )
        out.append(e)
    return out


# ---------------- 子图 ----------------

def build_subgraph(
    con,
    kind: str,
    ident: str,
    *,
    word_limit: int = 26,
    partner_limit: int = 8,
    sibling_limit: int = 14,
    include_parts: bool = True,
) -> dict[str, Any]:
    nodes: dict[str, dict] = {}
    edges: dict[str, dict] = {}
    info: dict[str, Any] = {"words_total": 0, "words_shown": 0, "partners_shown": 0, "variants_shown": 0}

    if kind == "entry":
        row = get_entry(con, ident)
        if not row:
            raise HTTPException(404, "词素不存在")
        center = entry_node(row, origin_chars=420)
        nodes[center["key"]] = center
        center_key = center["key"]
        info["words_total"] = entry_words_total(con, row["id"])

        words = entry_words(con, row["id"], word_limit)
        parts_map = parts_by_word(con, [w["id"] for w in words])

        # 先批量取回「词的其他部件」词素，避免逐条查库
        extra_ids: list[str] = []
        if include_parts:
            for w in words:
                used = 0
                for p in parts_map.get(w["id"], []):
                    if used >= 3:
                        break
                    mid = p["morpheme_id"]
                    if not mid or mid == row["id"]:
                        continue
                    # 只纳入有词族的实义部件，避免把 df=1 的噪声切分铺满画布
                    if p["type"] == "root" and not p["meaning_zh"]:
                        continue
                    extra_ids.append(mid)
                    used += 1
        extra_rows = entries_by_ids(con, extra_ids[: MAX_NODES - 20])
        for mid, erow in extra_rows.items():
            nodes[f"entry:{mid}"] = entry_node(erow, origin_chars=160)

        for w in words:
            node = word_node(w, parts_map.get(w["id"], []))
            nodes[node["key"]] = node
            edges[f"{node['key']}>{center_key}|part"] = _edge(node["key"], center_key, "part", weight=2)
            if not include_parts:
                continue
            for p in parts_map.get(w["id"], []):
                mid = p["morpheme_id"]
                if not mid or f"entry:{mid}" not in nodes:
                    continue
                edges[f"{node['key']}>entry:{mid}|part"] = _edge(node["key"], f"entry:{mid}", "part", weight=1)
        info["words_shown"] = len(words)

        if info["words_total"] <= 800:
            partners = entry_partners(con, row["id"], partner_limit)
            missing = [p["id"] for p in partners if f"entry:{p['id']}" not in nodes]
            for mid, prow in entries_by_ids(con, missing).items():
                if len(nodes) < MAX_NODES:
                    nodes[f"entry:{mid}"] = entry_node(prow, origin_chars=160)
            for p in partners:
                key = f"entry:{p['id']}"
                if key in nodes:
                    edges[f"{center_key}>{key}|partner"] = _edge(center_key, key, "partner", weight=p["co"])
                    info["partners_shown"] += 1

        variant_ids = [v for v in _variants(row) if v != row["id"]]
        vrows = entries_by_ids(con, variant_ids)
        for vid, vrow in vrows.items():
            key = f"entry:{vid}"
            if key not in nodes:
                if len(nodes) >= MAX_NODES:
                    continue
                nodes[key] = entry_node(vrow, origin_chars=160)
            edges[f"{center_key}>{key}|variant"] = _edge(center_key, key, "variant", weight=1)
            info["variants_shown"] += 1

    elif kind == "word":
        row = get_word(con, ident)
        if not row:
            raise HTTPException(404, "单词不存在")
        parts_map = parts_by_word(con, [row["id"]])
        center = word_node(row, parts_map.get(row["id"], []))
        nodes[center["key"]] = center
        center_key = center["key"]
        info["words_total"] = 1

        for p in parts_map.get(row["id"], []):
            mid = p["morpheme_id"]
            if not mid:
                continue
            key = f"entry:{mid}"
            if key not in nodes and len(nodes) < MAX_NODES:
                erow = get_entry(con, mid)
                if erow:
                    nodes[key] = entry_node(erow, origin_chars=420 if not nodes else 200)
            if key in nodes:
                edges[f"{center_key}>{key}|part"] = _edge(center_key, key, "part", weight=2)

        sibs = sibling_words(con, row, sibling_limit)
        sib_parts = parts_by_word(con, [s["id"] for s in sibs])
        for s in sibs:
            if len(nodes) >= MAX_NODES:
                break
            node = word_node(s, sib_parts.get(s["id"], []))
            nodes[node["key"]] = node
            edges[f"{center_key}>{node['key']}|sibling"] = _edge(
                center_key, node["key"], "sibling", weight=s["shared"]
            )
        info["words_shown"] = len(sibs) + 1
    else:
        raise HTTPException(400, "kind 只能是 entry / word")

    # 词族数量以 word_parts 实测为准（entries.family_count 历史上存在滞后）
    entry_keys = [k.split(":", 1)[1] for k in nodes if k.startswith("entry:")]
    if entry_keys:
        marks = ",".join("?" * len(entry_keys))
        for mid, cnt in con.execute(
            f"select morpheme_id, count(distinct word_id) from word_parts where morpheme_id in ({marks}) group by 1",
            entry_keys,
        ):
            node = nodes.get(f"entry:{mid}")
            if node:
                node["family"] = cnt

    # 人工关系：中心节点 + 已入图的节点之间；缺的一端补进来再连
    for e in manual_edges_for(con, list(nodes.keys())):
        for key in (e["source"], e["target"]):
            if key in nodes or len(nodes) >= MAX_NODES:
                continue
            m_kind, _, m_ident = key.partition(":")
            if m_kind == "entry":
                mrow = get_entry(con, m_ident)
                if mrow:
                    nodes[key] = entry_node(mrow, origin_chars=200)
            elif m_kind == "word":
                wrow = get_word(con, m_ident)
                if wrow:
                    pmap = parts_by_word(con, [wrow["id"]])
                    nodes[key] = word_node(wrow, pmap.get(wrow["id"], []))
        if e["source"] in nodes and e["target"] in nodes:
            edges[e["key"]] = e

    # 预算裁剪：词与词素超限时，先保留中心与词素，再砍词
    if len(nodes) > MAX_NODES:
        keep = [k for k in nodes if k == center_key or not k.startswith("word:")]
        drop = [k for k in nodes if k not in keep]
        for k in drop[: len(nodes) - MAX_NODES]:
            nodes.pop(k, None)
    edge_list = [e for e in edges.values() if e["source"] in nodes and e["target"] in nodes]

    return {
        "version": version(),
        "center": center_key,
        "nodes": list(nodes.values()),
        "edges": edge_list,
        "info": info,
    }


# ---------------- 节点详情 ----------------

def node_detail(con, kind: str, ident: str) -> dict[str, Any]:
    if kind == "entry":
        row = get_entry(con, ident)
        if not row:
            raise HTTPException(404, "词素不存在")
        node = entry_node(row, origin_chars=100000)
        evidence = []
        for ev in con.execute(
            """select id,label,site,page,url,quote,retrieved_at,tier,status,note
               from evidence where entry_id=? and coalesce(status,'published')='published'
               order by id limit 6""",
            (row["id"],),
        ):
            d = dict(ev)
            d["link"] = evidence_url(d["site"], d["page"], d.get("url"))
            d["tier_label"] = tier_label(d.get("tier", ""))
            evidence.append(d)
        node["evidence"] = evidence
        node["words_total"] = int(row["family_count"] or 0)
        node["family"] = node["words_total"] = entry_words_total(con, row["id"])
        node["word_samples"] = [
            {"id": w["id"], "word": w["word"], "gloss": w["gloss_zh"], "pos": w["pos"]}
            for w in entry_words(con, row["id"], 8)
        ]
        node["partners"] = [
            {"id": p["id"], "type": p["type"], "label": p["display"] or p["id"], "meaning": p["meaning_zh"], "co": p["co"]}
            for p in (entry_partners(con, row["id"], 10) if int(row["family_count"] or 0) <= 800 else [])
        ]
        books = []
        for b in con.execute(
            """select b.slug, b.title, s.no, s.title as section_title
               from book_sections s join books b on b.id = s.book_id
               where s.root_entry_id=? order by b.id, s.no limit 5""",
            (row["id"],),
        ):
            books.append(dict(b))
        node["books"] = books
    elif kind == "word":
        row = get_word(con, ident)
        if not row:
            raise HTTPException(404, "单词不存在")
        parts_map = parts_by_word(con, [row["id"]])
        node = word_node(row, parts_map.get(row["id"], []))
        node["evidence"] = []
        node["siblings_total"] = con.execute(
            """select count(distinct w.id) from words w join word_parts p on p.word_id=w.id
               where w.id != ? and p.morpheme_id in (
                 select morpheme_id from word_parts where word_id=? and morpheme_id is not null)""",
            (row["id"], row["id"]),
        ).fetchone()[0]
        node["books"] = []
    else:
        raise HTTPException(400, "kind 只能是 entry / word")

    keys = [node["key"]]
    manual = manual_edges_for(con, keys)
    node["manual"] = manual
    return node


# ---------------- 路由 ----------------

@router.get("/subgraph")
def subgraph(
    kind: str = Query(..., pattern="^(entry|word|auto)$"),
    id: str = Query(..., min_length=1),
    word_limit: int = Query(26, ge=4, le=80),
    partner_limit: int = Query(8, ge=0, le=20),
    sibling_limit: int = Query(14, ge=0, le=30),
    include_parts: bool = True,
):
    cache_key = f"sub|{kind}|{id}|{word_limit}|{partner_limit}|{sibling_limit}|{int(include_parts)}|{version()}"

    def factory():
        con = connect()
        try:
            k = kind
            if k == "auto":
                k = "entry" if get_entry(con, id) else "word"
            return build_subgraph(
                con,
                k,
                id,
                word_limit=word_limit,
                partner_limit=partner_limit,
                sibling_limit=sibling_limit,
                include_parts=include_parts,
            )
        finally:
            con.close()

    return _cached(cache_key, factory)


@router.get("/node/{kind}/{ident}")
def node(kind: str, ident: str):
    cache_key = f"node|{kind}|{ident}|{version()}"

    def factory():
        con = connect()
        try:
            return node_detail(con, kind, ident)
        finally:
            con.close()

    return _cached(cache_key, factory)


@router.get("/search")
def search(q: str = Query(..., min_length=1), limit: int = Query(16, ge=1, le=40)):
    cache_key = f"search|{q}|{limit}|{version()}"

    def factory():
        con = connect()
        try:
            q_stripped = q.strip()
            prefix = f"{q_stripped}%"
            like = f"%{q_stripped}%"
            rows = con.execute(
                f"""select {ENTRY_COLS} from entries
                    where form like ? or id like ?
                    order by family_count desc, length(form) limit ?""",
                (prefix, prefix, limit),
            ).fetchall()
            if len(rows) < limit:
                # 前缀命中不足时才扫释义与词源形式（较慢，但结果更全）
                seen = [r["id"] for r in rows]
                marks = ",".join("?" * len(seen)) if seen else "''"
                rows += con.execute(
                    f"""select {ENTRY_COLS} from entries
                        where id not in ({marks}) and (meaning_zh like ? or etymon like ?)
                        order by family_count desc, length(form) limit ?""",
                    list(seen) + [like, like, limit - len(rows)],
                ).fetchall()
            entries = [entry_node(r, origin_chars=0) for r in rows]
            exact = q_stripped.lower()
            wrows = con.execute(
                """select id,word,pos,gloss_zh,root_id from words
                   where word like ?
                   order by (word=?) desc, length(word), word limit ?""",
                (prefix, exact, max(4, limit // 2)),
            ).fetchall()
            words = [word_node(r, []) for r in wrows]
            nodes = entries + words
            # 完全同名的单词优先（很多词素 ID 与单词同形），其次精确词素，再按词族规模
            nodes.sort(key=lambda n: (
                0 if n["kind"] == "word" and (n["label"].lower() == exact) else
                1 if (n["label"].lower() == exact or n["id"].lower() == exact) else
                2 if n["kind"] == "entry" else 3,
                -int(n.get("family") or 0),
            ))
            return {"query": q, "nodes": nodes[: limit + 4]}
        finally:
            con.close()

    return _cached(cache_key, factory)


@router.get("/stats")
def stats():
    con = connect()
    try:
        return {
            "entries": dict(con.execute("select type,count(*) from entries group by type").fetchall()),
            "words": con.execute("select count(*) from words").fetchone()[0],
            "parts": con.execute("select count(*) from word_parts").fetchone()[0],
            "manual_edges": con.execute("select count(*) from graph_edges").fetchone()[0],
            "version": version(),
            "rel_labels": REL_LABELS,
            "editable_rels": list(GRAPH_RELS),
        }
    finally:
        con.close()
