"""模板优先切分落地：有模板的词直接用模板部件，无模板才保留 DP 结果。

- 模板部件逐段映射到 entries（按 form/id/variants 归一化匹配）；找不到的段记 link；
- 拼接必须等于单词（build_templates 已校验）；
- 已发布但切分与模板不符的，撤回草稿并记 admin_log。
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import unicodedata

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import review_proposals as rp  # noqa: E402

DB = os.path.join(ROOT, "data", "db", "etymology.db")


def norm(s: str) -> str:
    n = unicodedata.normalize("NFKD", s or "")
    return re.sub(r"[^a-z]", "", "".join(c for c in n if not unicodedata.combining(c)).lower())


import re  # noqa: E402


def build_entry_index(con) -> dict[str, tuple[str, str]]:
    idx: dict[str, tuple[str, str]] = {}
    for r in con.execute("select id,type,form,coalesce(extra_json,'') ej from entries"):
        forms = {str(r["form"])}
        try:
            forms |= {str(v) for v in (json.loads(r["ej"] or "{}").get("variants") or [])}
        except Exception:
            pass
        for f in forms:
            k = norm(f)
            if k and k not in idx:
                idx[k] = (r["id"], r["type"])
    return idx


def main() -> int:
    con = sqlite3.connect(DB, timeout=30)
    con.row_factory = sqlite3.Row
    idx = build_entry_index(con)
    tpls = {r["word"]: json.loads(r["parts_json"]) for r in con.execute("select word,parts_json from word_templates")}
    print("templates", len(tpls))

    applied = matched_parts = 0
    for word, parts in tpls.items():
        rec = con.execute("select id,status from research where word=?", (word,)).fetchone()
        if not rec:
            continue
        pieces = []
        for p in parts:
            k = norm(p)
            hit = idx.get(k)
            pieces.append(
                {
                    "surface": p.strip("-"),
                    "id": hit[0] if hit else None,
                    "type": hit[1] if hit else "link",
                    "from": "template",
                }
            )
            if hit:
                matched_parts += 1
        if norm("".join(p["surface"] for p in pieces)) != norm(word):
            continue
        root = None
        roots = [p for p in pieces if p.get("id") and p["type"] == "root"]
        if roots:
            root = max(roots, key=lambda x: len(x["surface"]))["id"]
        con.execute(
            "update research set morphemes_json=?, root_id=?, confidence='high' where id=?",
            (json.dumps(pieces, ensure_ascii=False), root, rec["id"]),
        )
        applied += 1
    con.commit()
    print("applied", applied, "matched_parts", matched_parts)

    # 回滚切分与模板不符的已发布词
    reverted = []
    for r in [dict(x) for x in con.execute("select w.id,w.word,w.root_id from words w")]:
        parts = tpls.get(r["word"])
        if not parts:
            continue
        cur = [
            (p["surface"], p["morpheme_id"])
            for p in con.execute("select surface,morpheme_id from word_parts where word_id=? order by seq", (r["id"],))
        ]
        want = [p.strip("-") for p in parts]
        if [c[0] for c in cur] == want:
            continue
        con.execute("delete from word_parts where word_id=?", (r["id"],))
        con.execute("delete from words where id=?", (r["id"],))
        con.execute("update research set status='draft' where word=?", (r["word"],))
        con.execute(
            "INSERT INTO admin_log(action,target,detail,created_at) VALUES(?,?,?,?)",
            (
                "words.template_revert",
                "words#%s" % r["id"],
                "%s 切分 %s 与模板 %s 不符，撤回" % (r["word"], "+".join(c[0] for c in cur), "+".join(want)),
                rp.now(),
            ),
        )
        reverted.append(r["word"])
    con.commit()
    print("reverted", len(reverted), reverted[:12])
    print("words", con.execute("select count(*) from words").fetchone()[0])
    con.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
