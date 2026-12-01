"""词源查询 CLI —— 供人和 Skill 共用。

用法：
  python scripts/etymology_cli.py lookup serendipity
  python scripts/etymology_cli.py lookup serendipity --json
  python scripts/etymology_cli.py expand invisible deportation
  python scripts/etymology_cli.py batch --file words.txt
  python scripts/etymology_cli.py roots --lang 拉丁语
  python scripts/etymology_cli.py sources fer
  python scripts/etymology_cli.py status

规则：
- 已在词库中的单词只读取，不重新抓取；
- 库外单词必须抓到 Wiktionary 原文才保存，抓不到就如实报“无来源”；
- 不生成原文之外的内容；未配置 AI 时中文留空。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import research  # noqa: E402

DB = os.path.join(ROOT, "data", "db", "etymology.db")


def db() -> sqlite3.Connection:
    con = sqlite3.connect(DB, timeout=20)
    con.row_factory = sqlite3.Row
    return con


def clean_words(raw: list[str]) -> list[str]:
    out = []
    for chunk in raw:
        out += re.split(r"[,;\s]+", chunk)
    words = []
    for w in out:
        w = w.strip().lower().strip(".,;:!?\"'“”‘’()（）[]")
        if w and re.fullmatch(r"[a-z][a-z'\-]{0,40}", w) and w not in words:
            words.append(w)
    return words


def word_record(word: str, use_ai: bool) -> dict:
    con = db()
    row = con.execute("select id,word,pos,gloss_zh,root_id,source_url,added_by from words where word=?", (word,)).fetchone()
    if row:
        parts = [
            dict(p)
            for p in con.execute(
                """select p.surface,p.kind,p.morpheme_id,e.display,e.meaning_zh,e.type
                   from word_parts p left join entries e on e.id=p.morpheme_id
                   where p.word_id=? order by p.seq""",
                (row["id"],),
            )
        ]
        family = con.execute(
            "select count(distinct w.id) from words w join word_parts p on p.word_id=w.id where p.morpheme_id in (select morpheme_id from word_parts where word_id=?)",
            (row["id"],),
        ).fetchone()[0]
        con.close()
        return {
            "word": row["word"], "in_db": True, "pos": row["pos"], "gloss_zh": row["gloss_zh"],
            "root_id": row["root_id"], "parts": parts, "family": family, "status": "published",
            "source_url": row["source_url"], "added_by": row["added_by"],
        }
    con.close()
    rec = research.research_and_save(word, use_ai=use_ai)
    rec["in_db"] = bool(rec.get("in_db"))
    return rec


def print_word(rec: dict) -> None:
    if rec.get("in_db"):
        print(f"{rec['word']}  [{rec.get('pos') or '?'}]  {rec.get('gloss_zh') or ''}")
        print(f"核心词根: {rec.get('root_id') or '—'}   同族: {rec.get('family', 0)} 词")
        print("构词:", " | ".join(f"{p['surface']}({p.get('type') or p.get('kind') or 'link'}:{p.get('morpheme_id') or '-'})" for p in rec.get("parts", [])))
        return
    print(f"{rec['word']}  [{rec.get('status')}]")
    if rec.get("pos") or rec.get("gloss_zh"):
        print(f"{rec.get('pos') or ''} {rec.get('gloss_zh') or ''}".strip())
    if rec.get("etymology_zh") or rec.get("summary_zh"):
        print("中文词源:", rec.get("etymology_zh") or rec.get("summary_zh"))
    if rec.get("etymology_en"):
        print("原文:", rec["etymology_en"][:600].replace("\n", " "))
    parts = rec.get("morphemes") or []
    print("切分:", " | ".join(f"{p.get('surface')}({p.get('type') or 'link'}:{p.get('id') or '-'})" for p in parts) or "未做强行切分")
    print(f"可信度: {rec.get('confidence') or '—'}   核心词根: {rec.get('root_id') or '—'}")
    print(f"来源: {rec.get('source_site')} / {rec.get('source_page')}  {rec.get('source_url') or ''}")
    print(f"性质: {rec.get('source_label')}（{rec.get('source_tier')}）")
    if rec.get("note"):
        print("备注:", rec["note"])


def cmd_lookup(args) -> int:
    words = clean_words(args.words)
    if not words:
        print("no valid word", file=sys.stderr)
        return 2
    for w in words:
        rec = word_record(w, use_ai=not args.no_ai)
        if args.json:
            print(json.dumps(rec, ensure_ascii=False, indent=2))
        else:
            print_word(rec)
            if len(words) > 1:
                print("-" * 50)
        if len(words) > 1:
            time.sleep(0.8)
    return 0


def cmd_expand(args) -> int:
    words = clean_words(args.words)
    if args.file:
        with open(args.file, "r", encoding="utf-8") as f:
            words += clean_words([f.read()])
    words = list(dict.fromkeys(words))
    if not words:
        print("no valid word", file=sys.stderr)
        return 2
    if len(words) > 200:
        print("一次最多 200 个单词", file=sys.stderr)
        return 2
    ok = fail = 0
    for i, w in enumerate(words, 1):
        try:
            rec = word_record(w, use_ai=not args.no_ai)
            ok += 1
            if args.json:
                print(json.dumps(rec, ensure_ascii=False))
            else:
                mark = "已在库" if rec.get("in_db") else rec.get("status", "")
                print(f"[{i}/{len(words)}] {w}  {mark}  {rec.get('confidence') or ''}")
        except Exception as e:
            fail += 1
            print(f"[{i}/{len(words)}] {w}  ERROR {e}", file=sys.stderr)
        if i < len(words):
            time.sleep(1.2)
    print(f"done: {ok}, failed: {fail}", file=sys.stderr)
    return 0 if not fail else 1


def cmd_roots(args) -> int:
    con = db()
    sql = "select id,form,meaning_zh,language,family_count from entries where type='root'"
    params = []
    if args.lang:
        sql += " and language like ?"
        params.append(args.lang + "%")
    sql += " order by family_count desc, id limit ?"
    params.append(args.limit)
    rows = [dict(r) for r in con.execute(sql, params)]
    con.close()
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
    else:
        for r in rows:
            print(f"{r['form']:<10} {r['meaning_zh']:<22} {r['language']:<8} {r['family_count']:>3} 词")
    return 0


def cmd_sources(args) -> int:
    con = db()
    rows = [
        dict(r)
        for r in con.execute(
            """select id,label,site,page,url,quote,retrieved_at,tier,status,note
               from evidence where entry_id=? order by id""",
            (args.entry,),
        )
    ]
    con.close()
    if args.json:
        for r in rows:
            r["link"] = f"https://{r['site']}/wiki/{r['page']}" if r["site"] and r["page"] else r["url"]
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return 0
    if not rows:
        print("no sources", file=sys.stderr)
        return 1
    for r in rows:
        print(f"#{r['id']}  {r['label']}  [{r['tier']}/{r['status']}]")
        print(f"  {r['site']} / {r['page']}  (抓取 {r['retrieved_at']})")
        print(f"  {(r['quote'] or '')[:500]}")
        if r.get("note"):
            print(f"  备注: {r['note']}")
        print()
    return 0


def cmd_status(args) -> int:
    con = db()
    data = {
        "entries": {r["type"]: r["count"] for r in con.execute("select type,count(*) count from entries group by type")},
        "words": con.execute("select count(*) from words").fetchone()[0],
        "words_status": {r["status"]: r["count"] for r in con.execute("select coalesce(status,'published') status,count(*) count from words group by 1")},
        "evidence": con.execute("select count(*) from evidence").fetchone()[0],
        "research": con.execute("select count(*) from research").fetchone()[0],
        "research_status": {r["status"]: r["count"] for r in con.execute("select status,count(*) count from research group by status")},
        "jobs_running": con.execute("select count(*) from research_jobs where status='running'").fetchone()[0],
        "ai": research.ai_enabled(),
        "db": DB,
    }
    con.close()
    print(json.dumps(data, ensure_ascii=False, indent=2))
    return 0


def main() -> int:
    p = argparse.ArgumentParser(description="英语词源查询 / 批量探源")
    sub = p.add_subparsers(dest="cmd", required=True)

    q = sub.add_parser("lookup", help="查一个或多个单词")
    q.add_argument("words", nargs="+")
    q.add_argument("--json", action="store_true")
    q.add_argument("--no-ai", action="store_true")
    q.set_defaults(func=cmd_lookup)

    e = sub.add_parser("expand", help="批量探源（逐个抓取）")
    e.add_argument("words", nargs="*")
    e.add_argument("--file", help="单词表文件，每行一个或逗号分隔")
    e.add_argument("--json", action="store_true")
    e.add_argument("--no-ai", action="store_true")
    e.set_defaults(func=cmd_expand)

    b = sub.add_parser("batch", help="同 expand")
    b.add_argument("words", nargs="*")
    b.add_argument("--file", required=True)
    b.add_argument("--json", action="store_true")
    b.add_argument("--no-ai", action="store_true")
    b.set_defaults(func=cmd_expand)

    r = sub.add_parser("roots", help="列出词根")
    r.add_argument("--lang", default="")
    r.add_argument("--limit", type=int, default=80)
    r.add_argument("--json", action="store_true")
    r.set_defaults(func=cmd_roots)

    s = sub.add_parser("sources", help="列出某个词素的全部信息源")
    s.add_argument("entry")
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_sources)

    st = sub.add_parser("status", help="库统计")
    st.set_defaults(func=cmd_status)

    args = p.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
