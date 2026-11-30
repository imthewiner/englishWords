"""共享的数据访问与来源链接工具。"""
from __future__ import annotations

import json
import os
import sqlite3
import urllib.parse

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH = os.path.join(BASE, "data", "db", "etymology.db")


def connect() -> sqlite3.Connection:
    con = sqlite3.connect(DB_PATH, timeout=20)
    con.row_factory = sqlite3.Row
    return con


def evidence_url(site: str, page: str, url: str | None = None) -> str:
    """优先使用后台录入的原始链接；否则按站点与页面名拼出可核查地址。"""
    if url:
        return url
    if not site or not page:
        return ""
    page = page.strip().replace(" ", "_")
    return f"https://{site}/wiki/{urllib.parse.quote(page)}"


def loads(value: str | None, fallback):
    try:
        return json.loads(value) if value else fallback
    except Exception:
        return fallback


def entry_payload(row: sqlite3.Row) -> dict:
    d = dict(row)
    d["chain"] = loads(d.pop("chain_json", None), [])
    extra = loads(d.pop("extra_json", None), {})
    d["extra"] = extra
    d["variants"] = extra.get("variants", [])
    return d


def research_payload(row: sqlite3.Row) -> dict:
    d = dict(row)
    d["morphemes"] = loads(d.pop("morphemes_json", None), [])
    d["source_link"] = evidence_url(d.get("source_site", ""), d.get("source_page", ""), d.get("source_url"))
    d["tier_label"] = tier_label(d.get("source_tier", ""))
    return d


TIER_LABELS = {
    "official": "官方 / 授权词典",
    "academic": "学术出版物",
    "community": "社区编纂 · 非官方",
    "web": "网络来源 · 未经核实",
}


def tier_label(tier: str) -> str:
    return TIER_LABELS.get(tier, "来源未分级")
