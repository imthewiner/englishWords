"""
词源库后台扩展表结构（幂等迁移）。

被 scripts/build_db.py 与 backend/app.py 共用：
- 为 evidence 增加 url / tier / status / note / added_by / updated_at
- 为 entries、words 增加 status / updated_at 等
- 新建 research（网络探源记录）、research_jobs（批量任务）、admin_log

tier 约定：
  official  官方或授权词典（如 OED、MW 订阅内容）
  academic  学术出版物 / 期刊
  community 社区编纂（Wiktionary、Wikipedia）
  web       一般网络来源，未经核实
"""
from __future__ import annotations

import sqlite3

TIERS = ("official", "academic", "community", "web")
STATUSES = ("published", "draft", "rejected")

# 人工关系（图谱里手工新增/编辑的连线）；构词关系不在此表，直接来自 word_parts。
GRAPH_RELS = ("cognate", "derived", "variant", "contrast", "related", "custom")


def _columns(con: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in con.execute(f"PRAGMA table_info({table})").fetchall()}


def _add(con: sqlite3.Connection, table: str, column: str, ddl: str) -> None:
    if column not in _columns(con, table):
        con.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")


def ensure_graph_schema(con: sqlite3.Connection) -> None:
    """关系图谱所需的结构（幂等）。启动时也会调用，故只做轻量 DDL。"""
    con.execute(
        """
        CREATE TABLE IF NOT EXISTS graph_edges (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          src_kind TEXT NOT NULL,          -- entry | word
          src_id   TEXT NOT NULL,
          dst_kind TEXT NOT NULL,
          dst_id   TEXT NOT NULL,
          rel      TEXT NOT NULL,          -- cognate / derived / variant / contrast / related / custom
          label    TEXT,                   -- 自定义连线说明，留空则用 rel 的中文名
          note     TEXT,
          weight   REAL DEFAULT 1,
          directed INTEGER DEFAULT 0,
          created_by TEXT DEFAULT 'admin',
          created_at TEXT,
          updated_at TEXT,
          UNIQUE(src_kind, src_id, dst_kind, dst_id, rel)
        )
        """
    )
    con.execute("CREATE INDEX IF NOT EXISTS idx_graph_src ON graph_edges(src_kind, src_id)")
    con.execute("CREATE INDEX IF NOT EXISTS idx_graph_dst ON graph_edges(dst_kind, dst_id)")
    con.execute("CREATE INDEX IF NOT EXISTS idx_words_word ON words(word)")
    con.execute("CREATE INDEX IF NOT EXISTS idx_entries_form ON entries(form)")
    con.commit()


def ensure_schema(con: sqlite3.Connection) -> None:
    # ---------- 既有表补列 ----------
    _add(con, "entries", "status", "TEXT DEFAULT 'published'")
    _add(con, "entries", "updated_at", "TEXT")
    _add(con, "words", "status", "TEXT DEFAULT 'published'")
    _add(con, "words", "source_url", "TEXT")
    _add(con, "words", "added_by", "TEXT DEFAULT 'seed'")
    _add(con, "words", "updated_at", "TEXT")

    _add(con, "evidence", "url", "TEXT")
    _add(con, "evidence", "tier", "TEXT DEFAULT 'community'")
    _add(con, "evidence", "status", "TEXT DEFAULT 'published'")
    _add(con, "evidence", "note", "TEXT")
    _add(con, "evidence", "added_by", "TEXT DEFAULT 'seed'")
    _add(con, "evidence", "updated_at", "TEXT")

    # ---------- 探源记录 ----------
    con.execute(
        """
        CREATE TABLE IF NOT EXISTS research (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          word TEXT UNIQUE NOT NULL,
          pos TEXT,
          gloss_zh TEXT,
          etymology_en TEXT,
          etymology_zh TEXT,
          summary_zh TEXT,
          source_site TEXT,
          source_page TEXT,
          source_url TEXT,
          source_tier TEXT DEFAULT 'community',
          source_label TEXT,
          morphemes_json TEXT,
          root_id TEXT,
          confidence TEXT,
          status TEXT DEFAULT 'draft',
          note TEXT,
          created_at TEXT,
          updated_at TEXT
        )
        """
    )
    # 证据锚定硬门（维护者 2026-12-01 授权）：anchor_ok=1 才可发布
    _add(con, "research", "anchor_ok", "INTEGER DEFAULT 0")
    _add(con, "research", "anchor_note", "TEXT")
    # 语言标签的英文侧（entries.language 存中文，etymology_en 是英文）
    _add(con, "entries", "language_en", "TEXT")
    # 旧的 research_jobs 用 TEXT 主键，插入会得到 NULL；这里直接重建为空表
    info = con.execute("PRAGMA table_info(research_jobs)").fetchall()
    if info and str(info[1][2]).upper() != "INTEGER":
        con.execute("DROP TABLE research_jobs")
    con.execute(
        """
        CREATE TABLE IF NOT EXISTS research_jobs (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          kind TEXT,
          query TEXT,
          total INTEGER DEFAULT 0,
          done INTEGER DEFAULT 0,
          failed INTEGER DEFAULT 0,
          status TEXT DEFAULT 'running',
          message TEXT,
          created_at TEXT,
          finished_at TEXT
        )
        """
    )
    con.execute(
        """
        CREATE TABLE IF NOT EXISTS admin_log (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          action TEXT,
          target TEXT,
          detail TEXT,
          created_at TEXT
        )
        """
    )

    # ---------- 旧数据补默认值 ----------
    con.execute("UPDATE evidence SET tier='community' WHERE tier IS NULL OR tier=''")
    con.execute("UPDATE evidence SET status='published' WHERE status IS NULL OR status=''")
    con.execute("UPDATE evidence SET added_by='seed' WHERE added_by IS NULL OR added_by=''")
    con.execute("UPDATE entries SET status='published' WHERE status IS NULL OR status=''")
    con.execute("UPDATE words SET status='published' WHERE status IS NULL OR status=''")
    con.execute("UPDATE words SET added_by='seed' WHERE added_by IS NULL OR added_by=''")

    # ---------- 索引 ----------
    con.execute("CREATE INDEX IF NOT EXISTS idx_evidence_tier ON evidence(tier)")
    con.execute("CREATE INDEX IF NOT EXISTS idx_evidence_status ON evidence(status)")
    con.execute("CREATE INDEX IF NOT EXISTS idx_research_status ON research(status)")
    con.execute("CREATE INDEX IF NOT EXISTS idx_words_status ON words(status)")
    ensure_graph_schema(con)
    con.commit()
