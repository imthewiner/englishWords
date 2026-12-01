"""从 SQLite 导出 Markdown（后台改过的内容也会同步到文档）。"""
from __future__ import annotations

import os
import sqlite3
import sys
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
from backend.store import evidence_url  # noqa: E402

DB = os.path.join(ROOT, "data", "db", "etymology.db")
MD = os.path.join(ROOT, "data", "md")
TODAY = datetime.now().strftime("%Y-%m-%d")
TIER = {"official": "官方/授权", "academic": "学术", "community": "社区·非官方", "web": "网络·未核实"}


def db():
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    return con


def safe_link(site: str, page: str, url: str | None) -> str:
    link = evidence_url(site, page, url)
    if "wikipedia.org" in link:
        return ""
    return link


def md_cell(s: str) -> str:
    return (s or "").replace("|", "｜").replace("\n", " ")


RESERVED = {"con", "prn", "aux", "nul"} | {f"com{i}" for i in range(1, 10)} | {f"lpt{i}" for i in range(1, 10)}


def md_name(entry_id: str) -> str:
    """Windows 保留设备名不能作为文件名，导出时统一加下划线。"""
    return f"{entry_id}_" if (entry_id or "").lower() in RESERVED else entry_id


def parts_of(con, word_id: int) -> list[dict]:
    return [
        dict(r)
        for r in con.execute(
            """select p.surface,p.start_pos,p.end_pos,p.kind,p.morpheme_id,e.type,e.display
               from word_parts p left join entries e on e.id=p.morpheme_id
               where p.word_id=? order by p.seq""",
            (word_id,),
        )
    ]


def seg(parts: list[dict], highlight: str | None = None) -> str:
    out = []
    for p in parts:
        s = p["surface"]
        out.append(f"**{s}**" if highlight and p.get("morpheme_id") == highlight else s)
    return md_cell(" + ".join(out))


def family(con, entry_id: str):
    rows = con.execute(
        """select distinct w.id,w.word,w.pos,w.gloss_zh,w.root_id
           from words w join word_parts p on p.word_id=w.id
           where p.morpheme_id=? order by (w.root_id=?) desc, length(w.word)""",
        (entry_id, entry_id),
    ).fetchall()
    return rows


def main(prune: bool = False) -> None:
    for sub in ("letters", "roots", "affixes"):
        os.makedirs(os.path.join(MD, sub), exist_ok=True)
    con = db()
    entries = [dict(r) for r in con.execute("select * from entries order by type,id")]
    counts = {r["type"]: r["count"] for r in con.execute("select type,count(*) count from entries group by type")}
    words = con.execute("select count(*) from words").fetchone()[0]
    evidence = con.execute("select count(*) from evidence").fetchone()[0]
    research = con.execute("select count(*) from research").fetchone()[0]

    index = [
        "# 英语单词词源知识库 · 总索引", "",
        f"生成日期：{TODAY}", "",
        f"- 字母：{counts.get('letter', 0)}",
        f"- 词根：{counts.get('root', 0)}",
        f"- 前缀/后缀：{counts.get('prefix', 0) + counts.get('suffix', 0)}",
        f"- 单词：{words}",
        f"- 信息源：{evidence} 条",
        f"- 网络探源：{research} 条", "",
        "> 所有词源均保留原文、站点与抓取日期。当前来源为 Wiktionary / Wikipedia 社区编纂，属非官方来源，前台与后台均显式标注。", "",
        "## 字母", "",
    ]
    letters = [e for e in entries if e["type"] == "letter"]
    roots = [e for e in entries if e["type"] == "root"]
    affixes = [e for e in entries if e["type"] in ("prefix", "suffix")]
    index += [f"- [{e['form']}](letters/{md_name(e['id'])}.md) — {e['meaning_zh'] or ''}" for e in letters]
    index += ["", "## 拉丁语词根", ""]
    index += [f"- [{e['form']}](roots/{md_name(e['id'])}.md) — {e['meaning_zh'] or ''}" for e in roots if (e["language"] or "").startswith("拉丁")]
    index += ["", "## 古希腊语词根", ""]
    index += [f"- [{e['form']}](roots/{md_name(e['id'])}.md) — {e['meaning_zh'] or ''}" for e in roots if not (e["language"] or "").startswith("拉丁")]
    index += ["", "## 前缀", ""]
    index += [f"- [{e['form']}](affixes/{md_name(e['id'])}.md) — {e['meaning_zh'] or ''}" for e in affixes if e["type"] == "prefix"]
    index += ["", "## 后缀", ""]
    index += [f"- [{e['form']}](affixes/{md_name(e['id'])}.md) — {e['meaning_zh'] or ''}" for e in affixes if e["type"] == "suffix"]
    index += ["", "## 信息源", "", "- [信息源总表](99-信息源总表.md)", "- [探源草稿](98-探源草稿.md)", ""]
    with open(os.path.join(MD, "00-索引.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(index))

    def evidence_md(entry_id: str) -> list[str]:
        rows = con.execute("select * from evidence where entry_id=? order by id", (entry_id,)).fetchall()
        if not rows:
            return ["## 证据原文", "", "> （未抓取到）", ""]
        out = ["## 证据原文", ""]
        for ev in rows:
            link = safe_link(ev["site"], ev["page"], ev["url"])
            out += [f"> {md_cell(ev['quote'])}", ""]
            out.append(
                f"来源：{ev['site']} / {ev['page']} · {TIER.get(ev['tier'], '未分级')} · 抓取于 {ev['retrieved_at']}"
                + (f" · 链接：{link}" if link else "")
            )
            if ev["note"]:
                out.append(f"备注：{md_cell(ev['note'])}")
            out.append("")
        return out

    for e in letters:
        md = [f"# 字母 {e['form']}", "", f"> {e['meaning_zh'] or '字母起源'}", "",
              "## 起源", "", e["origin_zh"] or "", "", "## 形制演变", ""]
        chain = __import__("json").loads(e["chain_json"] or "[]")
        for i, c in enumerate(chain):
            if isinstance(c, str):
                md.append(f"{i+1}. {c}")
            else:
                md.append(f"{i+1}. {c.get('stage','')} — {c.get('form','')} — {c.get('note','')}")
        md += ["", "## 含义", "", e["meaning_zh"] or ""]
        if e["uncertain"]:
            md += ["", "> 说明：该字母的早期来源在学界仍有争议。"]
        md += [""] + evidence_md(e["id"])
        start = [r for r in roots if (r["form"] or "").lower().startswith((e["form"] or "").lower())]
        if start:
            md += ["## 以该字母开头的词根", ""]
            md += [f"- [{r['form']}]({md_name(r['id'])}.md) — {r['meaning_zh']}" for r in start]
        with open(os.path.join(MD, "letters", f"{md_name(e['id'])}.md"), "w", encoding="utf-8") as f:
            f.write("\n".join(md) + "\n")

    for e in roots + affixes:
        kind = {"root": "词根", "prefix": "前缀", "suffix": "后缀"}[e["type"]]
        sub = "roots" if e["type"] == "root" else "affixes"
        fam = family(con, e["id"])
        md = [f"# {kind} {e['form']}", "", f"> {e['language'] or ''} {e['etymon'] or ''} — {e['meaning_zh'] or ''}", "",
              "## 词源", "", e["origin_zh"] or "", "", "## 演变链", ""]
        chain = __import__("json").loads(e["chain_json"] or "[]")
        for i, c in enumerate(chain):
            md.append(f"{i+1}. {c if isinstance(c,str) else (c.get('stage','') + ' — ' + c.get('form',''))}")
        if e["uncertain"]:
            md += ["", "> 说明：该词素的更早来源在学界仍有争议。"]
        md += ["", f"## 相关单词（{len(fam)}）", "", "| 单词 | 词性 | 释义 | 拆解 |", "| --- | --- | --- | --- |"]
        for w in fam:
            md.append(f"| {w['word']} | {md_cell(w['pos'])} | {md_cell(w['gloss_zh'])} | {seg(parts_of(con, w['id']), e['id'])} |")
        md += [""] + evidence_md(e["id"])
        with open(os.path.join(MD, sub, f"{md_name(e['id'])}.md"), "w", encoding="utf-8") as f:
            f.write("\n".join(md) + "\n")

    # 信息源总表
    src = ["# 信息源总表", "", f"共 {evidence} 条；性质与审核状态由后台统一维护。", "",
           "| 词素 | 标签 | 性质 | 状态 | 站点 | 页面 | 链接 | 原文摘录 |", "| --- | --- | --- | --- | --- | --- | --- | --- |"]
    for ev in con.execute("select ev.*,e.form from evidence ev left join entries e on e.id=ev.entry_id order by ev.id"):
        link = safe_link(ev["site"], ev["page"], ev["url"])
        src.append(
            f"| {ev['form'] or ev['entry_id']} | {md_cell(ev['label'])} | {TIER.get(ev['tier'],'未分级')} | {ev['status']} | "
            f"{ev['site']} | {ev['page']} | {link} | {md_cell((ev['quote'] or '')[:160])} |"
        )
    with open(os.path.join(MD, "99-信息源总表.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(src) + "\n")

    # 探源草稿
    res = ["# 网络探源草稿", "", "> 非官方来源，未经审核不得当作定论。", ""]
    rows = con.execute("select * from research order by id desc").fetchall()
    if not rows:
        res.append("（暂无探源记录）")
    for r in rows:
        res += [f"## {r['word']}", "",
                f"- 状态：{r['status']}；可信度：{r['confidence'] or '—'}；核心词根：{r['root_id'] or '—'}",
                f"- 来源：{r['source_site']} / {r['source_page']}（{TIER.get(r['source_tier'],'未分级')}）",
                f"- 链接：{safe_link(r['source_site'], r['source_page'], r['source_url'])}", "",
                "> " + md_cell(r["etymology_en"] or "（无原文）"), ""]
        if r["etymology_zh"] or r["summary_zh"]:
            res += [r["etymology_zh"] or r["summary_zh"], ""]
        if r["note"]:
            res += [f"备注：{r['note']}", ""]
    with open(os.path.join(MD, "98-探源草稿.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(res) + "\n")

    con.close()

    if prune:
        expect = {
            "letters": {md_name(e["id"]) for e in letters},
            "roots": {md_name(e["id"]) for e in roots},
            "affixes": {md_name(e["id"]) for e in affixes},
        }
        removed = 0
        for sub, keep in expect.items():
            d = os.path.join(MD, sub)
            for fn in os.listdir(d):
                if not fn.endswith(".md"):
                    continue
                if fn[:-3] not in keep:
                    os.remove(os.path.join(d, fn))
                    removed += 1
        print(f"pruned {removed} stale md files")

    print(f"md ok: {len(letters)} letters, {len(roots)} roots, {len(affixes)} affixes, {evidence} sources")


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser()
    ap.add_argument("--prune", action="store_true",
                    help="删掉 letters/roots/affixes 下已不对应当前条目类型的旧 md（条目改型或合并后留的残骸）")
    args = ap.parse_args()
    main(prune=args.prune)
