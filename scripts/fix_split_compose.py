"""DXK-71 修正：把本轮发布的 1,073 条里与词源构词式不一致的切分改回构词式。

前因：reeval_ancestor 先试 DP 切分，DP 在长词上会切出 hand|bar|row、en|tomo|phobia
这类错切；而词源原文的「A + B」构词式是文本自证的切分，更可信。
本脚本对不一致的词逐条复验：部件全在 entries、拼接全等、>=1 root、残留门通过、
位置与词素类型不冲突 → 改写 word_parts / morphemes_json / root_id，并落 admin_log。
复验不过者保留原切分并列入待定清单。

用法：python scripts/fix_split_compose.py [--apply]
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import re
import sqlite3
import sys
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import gap_unlock  # noqa: E402
import research  # noqa: E402

DB = os.path.join(ROOT, "data", "db", "etymology.db")


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def form_map(con) -> dict[str, tuple[str, str]]:
    out: dict[str, tuple[str, str]] = {}
    for r in con.execute(
        "select id,type,form,coalesce(extra_json,'') from entries "
        "order by case when type='root' then 0 else 1 end"
    ):
        forms = [str(r[2]).strip().strip("-").lower()]
        try:
            for v in json.loads(r[3] or "{}").get("variants", []) or []:
                forms.append(str(v).strip().strip("-").lower())
        except Exception:
            pass
        for f in forms:
            if f:
                out.setdefault(f, (r[0], r[1]))
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=DB)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--out", default=os.path.join(ROOT, "_work", "fix_split_compose.json"))
    args = ap.parse_args()

    con = sqlite3.connect(args.db, timeout=60)
    con.row_factory = sqlite3.Row
    fmap = form_map(con)
    targets = [r[0] for r in con.execute(
        "select target from admin_log where action='words.publish_ancestor_reeval'")]
    fixed: list[dict] = []
    pending: list[dict] = []
    same = 0
    for t in targets:
        try:
            wid = int(t.split("#")[1])
        except Exception:
            continue
        wr = con.execute("select word, root_id from words where id=?", (wid,)).fetchone()
        if not wr:
            continue
        w = wr[0]
        cur = [r[0] for r in con.execute(
            "select surface from word_parts where word_id=? order by seq", (wid,))]
        rr = con.execute("select id, etymology_en from research where word=?", (w,)).fetchone()
        comp = gap_unlock.compose_parts((rr[1] if rr else "") or "", w)
        if not comp or [p.lower() for p in comp] == [p.lower() for p in cur]:
            same += 1
            continue
        pieces = []
        miss = False
        for i, p in enumerate(comp):
            hit = fmap.get(p)
            if not hit:
                miss = True
                break
            pieces.append({"surface": p, "id": hit[0], "type": hit[1]})
        if miss:
            pending.append({"word": w, "cur": cur, "compose": comp, "why": "部件不在 entries"})
            continue
        if "".join(p["surface"] for p in pieces).lower() != w:
            pending.append({"word": w, "cur": cur, "compose": comp, "why": "拼接不全等"})
            continue
        roots = [p for p in pieces if p["type"] == "root" and p["id"]]
        if not roots:
            pending.append({"word": w, "cur": cur, "compose": comp, "why": "无 root"})
            continue
        bad = None
        for i, p in enumerate(pieces):
            if i == 0 and p["type"] == "suffix":
                bad = "首位为后缀 %s" % p["surface"]
            elif i == len(pieces) - 1 and p["type"] == "prefix":
                bad = "末位为前缀 %s" % p["surface"]
            if bad:
                break
        if bad:
            pending.append({"word": w, "cur": cur, "compose": comp, "why": bad})
            continue
        ok_res, why = research.residue_ok(pieces, w)
        if not ok_res:
            pending.append({"word": w, "cur": cur, "compose": comp, "why": why})
            continue
        root = max(roots, key=lambda p: len(p["surface"]))["id"]
        fixed.append({"word": w, "id": wid, "cur": cur, "new": comp, "root": root,
                      "parts": pieces, "rid": (rr[0] if rr else None)})

    out = {
        "generated_at": now(),
        "targets": len(targets),
        "same": same,
        "fixable": len(fixed),
        "pending": pending,
        "fixed_sample": [{"word": f["word"], "cur": "|".join(f["cur"]),
                          "new": "|".join(f["new"])} for f in fixed[:20]],
    }
    if args.apply and fixed:
        ts = now()
        mids = set()
        for f in fixed:
            wid = f["id"]
            old = con.execute("select morpheme_id from word_parts where word_id=?", (wid,)).fetchall()
            mids.update(r[0] for r in old if r[0])
            con.execute("delete from word_parts where word_id=?", (wid,))
            pos = 0
            for seq, p in enumerate(f["parts"]):
                con.execute(
                    "insert into word_parts(word_id,seq,morpheme_id,surface,start_pos,end_pos,kind) "
                    "values(?,?,?,?,?,?,?)",
                    (wid, seq, p["id"], p["surface"], pos, pos + len(p["surface"]), p["type"]),
                )
                pos += len(p["surface"])
            mj = [{"surface": p["surface"], "id": p["id"], "type": p["type"], "from": "compose_fix"}
                  for p in f["parts"]]
            con.execute("update words set root_id=? where id=?", (f["root"], wid))
            if f.get("rid"):
                con.execute("update research set root_id=?, morphemes_json=? where id=?",
                            (f["root"], json.dumps(mj, ensure_ascii=False), f["rid"]))
            con.execute(
                "insert into admin_log(action,target,detail,created_at) values(?,?,?,?)",
                ("words.fix_split_compose", "words#%s" % wid,
                 "%s | 原 %s | 改 %s | 原因：DP 切分与词源构词式不一致，按构词式改回"
                 % (f["word"], " + ".join(f["cur"]), " + ".join(f["new"])), ts),
            )
            mids.update(p["id"] for p in f["parts"])
        for mid in mids:
            con.execute(
                "update entries set family_count=(select count(distinct word_id) from word_parts "
                "where morpheme_id=entries.id) where id=?", (mid,))
        con.commit()
        out["applied"] = len(fixed)
    with open(args.out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    print(json.dumps({k: out[k] for k in ("targets", "same", "fixable", "applied") if k in out},
                     ensure_ascii=False, indent=1))
    print("pending:", len(pending))
    for p in pending[:10]:
        print("  ", p["word"], p["why"], "|", "|".join(p["cur"]), "->", "|".join(p["compose"]))
    con.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
