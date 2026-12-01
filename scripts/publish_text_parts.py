"""DXK-74 I 阶段：发布「词源构词式」可发的词（text_expression 证据轮）。

与 E 阶段 publish_etym_compose 的区别：
  1) 部件缺失由 fill_text_parts.py 先行补齐（provenance=text_expression）；
  2) 结构门用 blocked_after_f.gate_split(compose_evidence=True)：
     显式构词式「A + B + …」拼接全等即证据，锚定门 / 整词祖先门不再适用
     （DXK-69 结论：整词祖先门在 compose 证据下是误杀，见 memory 21015d3a）；
  3) 复合型（_work/tpl_compound.jsonl）仍按政策不进 words；
  4) 无 root 的词，若最长构件是 master 整词，建同形 root（polyvalent_root）后发布；
     其余（前缀+后缀、无实词基）不硬造 root，留结构门不过。

边界：不动 seed 与已发布 words；单写库；--apply 前备份。

用法：
  python scripts/publish_text_parts.py --dry-run
  python scripts/publish_text_parts.py --apply
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import re
import shutil
import sqlite3
import sys
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import blocked_after_f as B  # noqa: E402
import gap_unlock  # noqa: E402
import research  # noqa: E402

DB = os.path.join(ROOT, "data", "db", "etymology.db")
BACKUP_DIR = os.path.join(ROOT, "_work", "backups")
COMPOSE_RE = re.compile(
    r"[A-Za-z\u00c0-\u024f][A-Za-z\u00c0-\u024f\-]*"
    r"(?:\s*\+\s*-?[A-Za-z\u00c0-\u024f][A-Za-z\u00c0-\u024f\-]*)+"
)


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def norm(s: str) -> str:
    return re.sub(r"[^A-Za-z\u00c0-\u024f]", "", str(s or "")).lower()


def all_compose_parts(txt: str, word: str) -> list[list[str]]:
    out = []
    for m in COMPOSE_RE.finditer(txt or ""):
        raw = [x.strip() for x in m.group(0).split("+")]
        parts = [norm(x) for x in raw]
        if not parts or not all(parts) or "".join(parts) != word:
            continue
        # 专名构件（Mac- + Adam）不是英语词素，整条拆法弃用
        if any(len(x.lstrip("-")) > 1 and x.lstrip("-")[:1].isupper() for x in raw):
            continue
        out.append(parts)
    return out


def first_sentence(text: str, limit: int = 240) -> str:
    t = (text or "").strip().replace("\n", " ")
    for sep in (". ", "。", "; "):
        i = t.find(sep)
        if 0 < i < limit:
            return t[: i + len(sep)].strip()
    return t[:limit]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=DB)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--sample", type=int, default=20)
    ap.add_argument("--out", default=os.path.join(ROOT, "_work", "i_publish.json"))
    args = ap.parse_args()
    if not (args.apply or args.dry_run):
        args.dry_run = True

    con = sqlite3.connect(args.db, timeout=60)
    con.row_factory = sqlite3.Row
    ent = B.Entries(con)
    words = {str(r[0]).lower() for r in con.execute("select word from words")}
    etym = {str(r[0]).lower(): (r[1] or "") for r in con.execute(
        "select word, etymology_en from research where etymology_en is not null and etymology_en != ''")}
    mj = {}
    for r in con.execute("select word, coalesce(morphemes_json,'[]') from research"):
        try:
            parts = [norm(p.get("surface", "")) for p in json.loads(r[1] or "[]")]
        except Exception:
            parts = []
        if parts and all(parts):
            mj[str(r[0]).lower()] = parts
    used_ids = {str(r[0]) for r in con.execute("select id from entries")}
    master = B.load_master()
    compounds = set(B.load_jsonl_parts(B.TPL_COMPOUND))
    tpl_affix = B.load_jsonl_parts(B.TPL_AFFIX)
    affix = B.load_affix_index()
    wl = json.load(open(os.path.join(ROOT, "_work", "affix_whitelist.json"), encoding="utf-8")) if os.path.exists(
        os.path.join(ROOT, "_work", "affix_whitelist.json")) else {}
    wlc = wl.get("counts") or {}
    pure_affix = set(wlc.get("prefix") or {}) | set(wlc.get("suffix") or {})

    def tpl_params_of(w: str) -> set[str]:
        out: set[str] = set()
        for row in affix.get(w, []):
            out.update(row.get("params") or [])
        return out

    create: list[dict] = []
    pub: list[dict] = []
    blocked: collections.Counter = collections.Counter()
    blocked_rows: list[dict] = []
    poly: list[dict] = []

    # 已发布切分表：仅用「已过门并发布」的切分做递归展开，避免草稿里的 DP 噪声切分
    split_of: dict[str, list[str]] = {}
    last_id = None
    buf: list[str] = []
    for r in con.execute(
            "select w.id, w.word, wp.surface from words w join word_parts wp on wp.word_id=w.id "
            "order by w.id, wp.seq"):
        if r[0] != last_id:
            if last_id is not None and buf:
                split_of[last_word] = buf
            last_id, last_word, buf = r[0], str(r[1]).lower(), [str(r[2]).lower()]
        else:
            buf.append(str(r[2]).lower())
    if last_id is not None and buf:
        split_of[last_word] = buf

    def expand(parts: list[str], depth: int = 0) -> list[str]:
        out: list[str] = []
        for p in parts:
            sub = split_of.get(p)
            if (depth < 4 and sub and len(p) >= 3
                    and "".join(sub) == p and any(x not in ("",) for x in sub)):
                out.extend(expand(sub, depth + 1))
            else:
                out.append(p)
        return out

    for w in sorted(master - words):
        txt = etym.get(w, "")
        if not txt.strip():
            continue
        if tpl_affix.get(w):
            continue  # 模板路径已由 F/G 处理
        matches = all_compose_parts(txt, w)
        if not matches:
            continue
        if w in compounds:
            blocked["复合型（政策：不进 words）"] += 1
            continue

        # 构词式 → 递归展开已发布整词基（abnormal + ly → ab|norm|al|ly）；
        # 展开后若无 root（aero|naut|ic 里 naut 只登记为后缀）或展开成自由词复合
        # （barnstorm|er → barn|storm|er），回退未展开拆法。
        def free_compound(ps: list[dict]) -> bool:
            return sum(1 for p in ps if p["type"] == "root" and p["surface"] in master
                       and p["surface"] not in pure_affix) >= 2

        best = None
        best_key = None
        saw_parts = False
        for parts in matches:
            for opt in (expand(parts), parts):
                pieces = B.seg_pieces(ent, w, opt, "compose")
                if not all(p.get("id") for p in pieces):
                    continue
                saw_parts = True
                if free_compound(pieces):
                    continue
                has_root = 1 if any(p.get("type") == "root" for p in pieces) else 0
                key = (has_root, len(pieces))
                if best_key is None or key > best_key:
                    best_key = key
                    best = pieces
        if best is None:
            if saw_parts:
                blocked["复合型（政策：不进 words）"] += 1
            else:
                blocked["部件未建档"] += 1
            continue
        pieces = best

        # 无 root：最长构件是 master 整词 → 建同形 root（polyvalent）
        if not any(p.get("type") == "root" for p in pieces):
            pool = [p for p in pieces if p.get("type") not in ("letter",)] or pieces
            base = max(pool, key=lambda p: len(p["surface"]))
            form = norm(base["surface"])
            if form in master and len(form) >= 3:
                rid = form + ".root"
                if (form, "root") not in ent.entry_of:
                    if rid in used_ids:
                        rid = "%s.%s" % (form, "root")
                    used_ids.add(rid)
                    ent.entry_of[(form, "root")] = rid
                    ent.form_cands.setdefault(form, []).append((rid, "root"))
                    create.append({"id": rid, "type": "root", "form": form})
                    poly.append({"form": form, "id": rid, "evidence": "polyvalent_base"})
                base["id"] = ent.entry_of[(form, "root")]
                base["type"] = "root"

        gate = B.gate_split(ent, w, pieces, txt, tpl_params_of(w), False,
                            compose_evidence=True)
        if gate:
            blocked[gate.split("：")[0]] += 1
            if len(blocked_rows) < 30:
                blocked_rows.append({"word": w, "gate": gate,
                                     "parts": [p["surface"] for p in pieces]})
            continue
        root_id = max((p for p in pieces if p["type"] == "root"),
                      key=lambda p: len(p["surface"]))["id"]
        pub.append({"word": w, "parts": pieces, "root_id": root_id,
                    "etym": " + ".join(p["surface"] for p in pieces),
                    "first_sentence": first_sentence(txt)})
        split_of[w] = [p["surface"].lower() for p in pieces]

    out = {
        "generated_at": now(),
        "db": os.path.relpath(args.db, ROOT).replace("\\", "/"),
        "words_before": len(words),
        "publish_planned": len(pub),
        "entries_to_create": len(create),
        "polyvalent_roots": len(poly),
        "blocked": dict(blocked.most_common()),
        "blocked_examples": blocked_rows,
        "polyvalent_sample": poly[:20],
        "sample": pub[: args.sample],
        "publish_rows": pub,
    }

    if args.apply and pub:
        os.makedirs(BACKUP_DIR, exist_ok=True)
        bak = os.path.join(BACKUP_DIR, "etymology.db.bak-" + datetime.now().strftime("%Y%m%d-%H%M%S"))
        shutil.copy2(args.db, bak)
        out["backup"] = os.path.relpath(bak, ROOT).replace("\\", "/")
        ts = now()
        for e in create:
            con.execute(
                "insert into entries(id,type,form,display,meaning_zh,meaning_en,language,etymon,"
                "uncertain,extra_json,family_count,status,updated_at) "
                "values(?,?,?,?,'','','',null,0,?,0,'published',?)",
                (e["id"], e["type"], e["form"], e["form"],
                 json.dumps({"source": "dxk74_polyvalent", "df": 1,
                             "provenance": "polyvalent_base",
                             "note": "与已有词缀同形，作词基时建同形 root"},
                            ensure_ascii=False), ts),
            )
        for rec in pub:
            w = rec["word"]
            rr = con.execute("select id,pos,gloss_zh,source_url from research where word=?", (w,)).fetchone()
            pos = rr[1] if rr else ""
            gloss = rr[2] if rr else ""
            src = rr[3] if rr else ""
            cur = con.execute(
                "insert into words(word,pos,gloss_zh,root_id,status,source_url,added_by,updated_at) "
                "values(?,?,?,?,'published',?,'auto_approve',?)",
                (w, pos or "", gloss or "", rec["root_id"], src or "", ts),
            )
            wid = cur.lastrowid
            pos_i = 0
            for seq, piece in enumerate(rec["parts"]):
                con.execute(
                    "insert into word_parts(word_id,seq,morpheme_id,surface,start_pos,end_pos,kind) "
                    "values(?,?,?,?,?,?,?)",
                    (wid, seq, piece["id"], piece["surface"], pos_i,
                     pos_i + len(piece["surface"]), piece["type"]),
                )
                pos_i += len(piece["surface"])
            n = con.execute("select count(*) from word_parts where word_id=?", (wid,)).fetchone()[0]
            if n != len(rec["parts"]):
                raise RuntimeError("%s: word_parts %d != parts %d" % (w, n, len(rec["parts"])))
            mj = [{"surface": x["surface"], "id": x["id"], "type": x["type"], "from": "text_expression"}
                  for x in rec["parts"]]
            if rr:
                con.execute(
                    "update research set status='published', root_id=?, confidence='high', "
                    "morphemes_json=?, note=?, anchor_ok=1, anchor_note=?, updated_at=? where id=?",
                    (rec["root_id"], json.dumps(mj, ensure_ascii=False),
                     "evidence:text_expression | quote: " + rec["first_sentence"][:200],
                     "构词式全等：" + rec["etym"], ts, rr[0]),
                )
            con.execute(
                "insert into admin_log(action,target,detail,created_at) values(?,?,?,?)",
                ("words.publish_text_parts", "words#%s" % wid,
                 "%s | %s | evidence_kind=text_expression | quote=%s"
                 % (w, rec["etym"], rec["first_sentence"][:160]), ts),
            )
        con.execute(
            "insert into admin_log(action,target,detail,created_at) values(?,?,?,?)",
            ("words.publish_text_parts", "batch",
             "发布 %d 条；新建 polyvalent root %d 条；blocked=%s"
             % (len(pub), len(create), json.dumps(dict(blocked.most_common()), ensure_ascii=False)), ts),
        )
        mids = {p["id"] for rec in pub for p in rec["parts"]}
        for mid in mids:
            con.execute(
                "update entries set family_count=(select count(distinct word_id) from word_parts "
                "where morpheme_id=entries.id) where id=?", (mid,))
        con.commit()
        out["words_added"] = len(pub)
        out["words_after"] = con.execute("select count(*) from words").fetchone()[0]
        out["entries_after"] = con.execute("select count(*) from entries").fetchone()[0]

    with open(args.out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    print(json.dumps({k: out[k] for k in
                      ("words_before", "publish_planned", "entries_to_create", "polyvalent_roots",
                       "blocked", "words_added", "words_after", "entries_after") if k in out},
                     ensure_ascii=False, indent=1))
    print("\n--- sample %d ---" % len(out["sample"]))
    for r in out["sample"]:
        print("%-22s %s" % (r["word"], " | ".join(
            "%s(%s)" % (p["surface"], p["type"]) for p in r["parts"])))
    con.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
