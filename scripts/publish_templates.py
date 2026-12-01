"""B 计划：按词缀型模板补词素库（entries）并把 words 扩量（DXK-67）。

数据源固定：_work/tpl_affix.jsonl（5,932 条词缀型模板词，拼接全等已校验）。

步骤
  1. 收集全部部件，按位置定类型：
       首部件 → prefix，末部件 → suffix，中间 → root
     两部件时：末件是已知后缀 → 首件 root；首件是已知前缀 → 末件 root；
               都不是 → 较长者为 root（另一件按位置定 prefix/suffix）。
  2. 建档门槛：长度 ≥2；单字母部件（a/y/s/o）要求 df ≥30；
     单字母只允许作词缀（a→prefix，y/s→suffix），不建 root；
     词缀（prefix/suffix）按 --min-df（默认 2），root 按 --root-min-df（默认 2）；
     --df1-bound-only 时，df 不到门槛的部件只有「不在 WordNet 词表」（不是英语整词）才放行——
     挡掉 articulation/ear/gain 这类整词，放行 lexico/abdomin/hecto 这类黏着词根；
     与已有 prefix/suffix 同形的不得建 root；类型与位置冲突的词整条跳过。
  3. 发布条件：全部部件都在 entries + 拼接全等 + ≥1 root + 残留 30%/3。
     evidence_kind='template'（写入 admin_log 与 research.note）。

用法
  python scripts/publish_templates.py --dry-run            # 只测算 + 20 条自检
  python scripts/publish_templates.py --apply              # 备份 → 写库 → 导出
  python scripts/publish_templates.py --dry-run --min-df 1 # 词缀门槛敏感性测算
  python scripts/publish_templates.py --apply --df1-bound-only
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
DB = os.path.join(ROOT, "data", "db", "etymology.db")
SRC = os.path.join(ROOT, "_work", "tpl_affix.jsonl")
MASTER = os.path.join(ROOT, "data", "wordlists", "master.txt")
BACKUP_DIR = os.path.join(ROOT, "_work", "backups")

SINGLE_LETTER_AFFIX = {"a": "prefix", "y": "suffix", "s": "suffix"}
SINGLE_LETTER_DF = {"a", "y", "s", "o"}


def load_master() -> set[str]:
    """WordNet 词表（68,251 词），用来区分「英语整词」与「黏着词根」。"""
    if not os.path.exists(MASTER):
        return set()
    with open(MASTER, encoding="utf-8", errors="replace") as f:
        return {l.strip().lower() for l in f if l.strip()}


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def bare_form(form: str) -> str:
    """entry.form 去连字符/括号注，取开头字母串（`ad-`→ad，`-able`→able，`in-（不）`→in）。"""
    s = str(form or "").strip().lower().strip("-")
    m = re.match(r"[^\W\d_]+", s)
    return m.group(0) if m else ""


def load_entries(con: sqlite3.Connection) -> dict[str, set[str]]:
    """bare form -> {type}，含 extra_json.variants。"""
    out: dict[str, set[str]] = collections.defaultdict(set)
    for _id, typ, form, extra in con.execute(
        "select id, type, form, coalesce(extra_json,'') from entries"
    ):
        b = bare_form(form)
        if b:
            out[b].add(typ)
        try:
            for v in json.loads(extra or "{}").get("variants", []) or []:
                vb = bare_form(v)
                if vb:
                    out[vb].add(typ)
        except Exception:
            pass
    return out


def load_words(con: sqlite3.Connection) -> set[str]:
    return {w.lower() for (w,) in con.execute("select word from words")}


def desired_types(parts: list[str], P: set[str], S: set[str]) -> list[tuple[str, str]]:
    n = len(parts)
    if n == 1:
        return [(parts[0], "root")]
    if n >= 3:
        out = [(parts[0], "prefix")]
        out += [(p, "root") for p in parts[1:-1]]
        out.append((parts[-1], "suffix"))
        return out
    a, b = parts
    if b in S:
        return [(a, "root"), (b, "suffix")]
    if a in P:
        return [(a, "prefix"), (b, "root")]
    if len(a) >= len(b):
        return [(a, "root"), (b, "suffix")]
    return [(a, "prefix"), (b, "root")]


def assign_types(
    rows: list[dict], P: set[str], S: set[str], R: set[str]
) -> tuple[dict[str, str], collections.Counter]:
    votes: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    df: collections.Counter = collections.Counter()
    for r in rows:
        for p, t in desired_types(r["parts"], P, S):
            votes[p][t] += 1
        for p in r["parts"]:
            df[p] += 1

    prio = ["root", "prefix", "suffix"]
    gtype: dict[str, str] = {}
    for f, c in votes.items():
        if f in SINGLE_LETTER_AFFIX:            # 单字母只作词缀，绝不作 root
            gtype[f] = SINGLE_LETTER_AFFIX[f]
        elif f in P:
            gtype[f] = "prefix"
        elif f in S:
            gtype[f] = "suffix"
        elif f in R:
            gtype[f] = "root"                   # 已有 root 同形者沿用，不另建同形词缀
        else:
            gtype[f] = max(c.items(), key=lambda kv: (kv[1], -prio.index(kv[0])))[0]
    return gtype, df


def form_ok(
    f: str,
    df: int,
    typ: str,
    min_df: int,
    root_min_df: int,
    standalone: set[str],
    df1_bound_only: bool,
) -> bool:
    """建档门槛。词缀按 min_df，root 按 root_min_df。

    df1_bound_only=True 时，df 不到门槛的部件只有「不是英语整词」（黏着形式）才放行——
    挡掉 articulation/ear/gain 这类整词，放行 lexico/abdomin/hecto 这类黏着词根。
    """
    if not f.isalpha():
        return False
    if len(f) < 2:
        return f in SINGLE_LETTER_DF and df >= 30
    need = root_min_df if typ == "root" else min_df
    if df >= need:
        return True
    return bool(df1_bound_only) and df >= 1 and f not in standalone


def plan(
    con: sqlite3.Connection,
    rows: list[dict],
    min_df: int = 2,
    root_min_df: int = 2,
    df1_bound_only: bool = False,
    standalone: set[str] | None = None,
    create_entries: bool = True,
) -> dict:
    standalone = standalone or set()
    existing = load_entries(con)
    P = {f for f, ts in existing.items() if "prefix" in ts}
    S = {f for f, ts in existing.items() if "suffix" in ts}
    R = {f for f, ts in existing.items() if "root" in ts}
    words_now = load_words(con)
    gtype, df = assign_types(rows, P, S, R)

    # ---- 建档清单 ----
    create: list[dict] = []
    used_ids = {i for (i,) in con.execute("select id from entries")}
    entry_of: dict[tuple[str, str], str] = {}
    for r in con.execute("select id, type, form, coalesce(extra_json,'') from entries"):
        eid, typ, form, extra = r
        for f in [bare_form(form)] + [bare_form(v) for v in json.loads(extra or "{}").get("variants", []) or []]:
            if f:
                entry_of.setdefault((f, typ), eid)

    blocked_forms: collections.Counter = collections.Counter()
    df1_roots = 0

    # 按位置定类型（维护者口径：首→prefix、末→suffix、中→root）。
    # 同一词形在不同位置可以同时拥有词缀与词根条目（如 al- 前缀 / -al 后缀），
    # 逐词解析，不再塌成全局单一类型。
    desired: dict[str, list[tuple[str, str]]] = {}
    need: collections.Counter = collections.Counter()
    for r in rows:
        dt = [
            (f, SINGLE_LETTER_AFFIX.get(f, t))
            for f, t in desired_types([x.lower() for x in r["parts"]], P, S)
        ]
        desired[r["word"].lower()] = dt
        for pair in dt:
            need[pair] += 1

    new_affix: set[str] = set()
    for (f, t), _cnt in sorted(need.items(), key=lambda kv: ({"prefix": 0, "suffix": 1, "root": 2}[kv[0][1]], kv[0][0])):
        if (f, t) in entry_of:
            if t != "root":
                new_affix.add(f)
            continue
        if not create_entries:
            continue
        if t == "root" and f in (P | S | new_affix):
            blocked_forms[f] += 1
            continue
        if not form_ok(f, df[f], t, min_df, root_min_df, standalone, df1_bound_only):
            blocked_forms[f] += 1
            continue
        if t == "root" and df[f] < root_min_df:
            df1_roots += 1
        eid = f if f not in used_ids else "%s.%s" % (f, t)
        used_ids.add(eid)
        entry_of[(f, t)] = eid
        if t != "root":
            new_affix.add(f)
        create.append({"id": eid, "type": t, "form": f, "df": df[f]})

    # ---- 发布清单 ----
    stats: collections.Counter = collections.Counter()
    blocked_part: collections.Counter = collections.Counter()
    blocked_df1_only = 0
    pub: list[dict] = []
    detail: list[dict] = []          # 挡下逐词原因（回报用，与 stats 同源）
    for r in rows:
        w = r["word"].lower()
        parts = [p.lower() for p in r["parts"]]
        if w in words_now:
            stats["已在 words"] += 1
            continue
        if "".join(parts) != w:
            stats["拼接不全等"] += 1
            detail.append({"word": w, "parts": parts, "reason": "拼接不全等"})
            continue
        if any(not p.isalpha() for p in parts):
            stats["部件含非字母"] += 1
            detail.append({"word": w, "parts": parts, "reason": "部件含非字母"})
            continue
        dt = desired[w]
        miss = [f for f, t in dt if (f, t) not in entry_of]
        if miss:
            stats["部件未建档"] += 1
            if all(df[f] < 2 for f in miss):
                blocked_df1_only += 1
            for f in miss:
                blocked_part[f] += 1
            detail.append({
                "word": w, "parts": parts, "reason": "部件未建档",
                "need": [[f, t] for f, t in dt if (f, t) not in entry_of],
                "has": {f: sorted(existing.get(f, set())) for f, _t in dt},
            })
            continue
        if not any(t == "root" for _f, t in dt):
            stats["无 root"] += 1
            detail.append({"word": w, "parts": parts, "reason": "无 root",
                           "need": [[f, t] for f, t in dt], "has": {}})
            continue
        pieces = [{"surface": f, "id": entry_of[(f, t)], "type": t} for f, t in dt]
        longest, total, ratio = residue_stats(pieces, w)
        if longest >= 3 or ratio >= 0.30:
            stats["残留过大"] += 1
            detail.append({"word": w, "parts": parts, "reason": "残留过大",
                           "need": [[f, t] for f, t in dt], "has": {}})
            continue
        root_id = max(
            (p for p in pieces if p["type"] == "root"), key=lambda x: len(x["surface"])
        )["id"]
        pub.append({"word": w, "parts": pieces, "root_id": root_id})

    return {
        "create": create,
        "pub": pub,
        "stats": stats,
        "detail": detail,
        "blocked_part": blocked_part,
        "blocked_df1_only": blocked_df1_only,
        "blocked_forms": blocked_forms,
        "df1_roots": df1_roots,
        "df": df,
        "gtype": gtype,
        "words_now": len(words_now),
    }


def residue_stats(pieces: list[dict], word: str) -> tuple[int, int, float]:
    links = [p for p in pieces if not p.get("id")]
    longest = max((len(str(p["surface"])) for p in links), default=0)
    total = sum(len(str(p["surface"])) for p in links if len(str(p["surface"])) > 1)
    return longest, total, total / max(len(word), 1)


def backup_db(db: str | None = None) -> str:
    os.makedirs(BACKUP_DIR, exist_ok=True)
    dst = os.path.join(BACKUP_DIR, "etymology.db.bak-" + datetime.now().strftime("%Y%m%d-%H%M%S"))
    shutil.copy2(db or DB, dst)
    return dst


def apply(con: sqlite3.Connection, p: dict) -> dict:
    ts = now()
    for e in p["create"]:
        con.execute(
            "insert into entries(id,type,form,display,meaning_zh,meaning_en,language,etymon,"
            "uncertain,extra_json,family_count,status,updated_at) "
            "values(?,?,?,?,'','','',null,0,?,0,'published',?)",
            (
                e["id"],
                e["type"],
                e["form"],
                e["form"],
                json.dumps(
                    {"source": "template_affix", "df": e["df"], "provenance": "template"},
                    ensure_ascii=False,
                ),
                ts,
            ),
        )

    added = 0
    for rec in p["pub"]:
        w = rec["word"]
        # 发布前置硬条件（维护者 2026-12-01）：部件非空，且落库后 word_parts 行数必须等于部件数
        if not rec["parts"]:
            continue
        rr = con.execute(
            "select id, pos, gloss_zh, source_url from research where word=?", (w,)
        ).fetchone()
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
            surf = piece["surface"]
            con.execute(
                "insert into word_parts(word_id,seq,morpheme_id,surface,start_pos,end_pos,kind) "
                "values(?,?,?,?,?,?,?)",
                (wid, seq, piece["id"], surf, pos_i, pos_i + len(surf), piece["type"]),
            )
            pos_i += len(surf)
        n_parts = con.execute("select count(*) from word_parts where word_id=?", (wid,)).fetchone()[0]
        if n_parts != len(rec["parts"]):
            raise RuntimeError("%s: word_parts 行数 %d != 部件数 %d" % (w, n_parts, len(rec["parts"])))
        mj = [
            {"surface": x["surface"], "id": x["id"], "type": x["type"], "from": "template"}
            for x in rec["parts"]
        ]
        if rr:
            con.execute(
                "update research set status='published', root_id=?, confidence='high', "
                "morphemes_json=?, note='evidence:template', updated_at=? where id=?",
                (rec["root_id"], json.dumps(mj, ensure_ascii=False), ts, rr[0]),
            )
        con.execute(
            "insert into admin_log(action,target,detail,created_at) values(?,?,?,?)",
            (
                "words.publish_template",
                "words#%s" % wid,
                "%s | %s | evidence_kind=template"
                % (w, " + ".join("%s(%s)" % (x["surface"], x["type"]) for x in rec["parts"])),
                ts,
            ),
        )
        added += 1

    mids = {x["id"] for rec in p["pub"] for x in rec["parts"]}
    for mid in mids:
        con.execute(
            "update entries set family_count=(select count(distinct word_id) from word_parts "
            "where morpheme_id=entries.id) where id=?",
            (mid,),
        )
    con.commit()
    return {"entries_added": len(p["create"]), "words_added": added}


def selfcheck(con: sqlite3.Connection, p: dict, n: int = 20) -> list[dict]:
    """跨字母段抽检：按首字母分组，均匀取样。"""
    pub = sorted(p["pub"], key=lambda x: x["word"])
    buckets: dict[str, list[dict]] = collections.defaultdict(list)
    for rec in pub:
        buckets[rec["word"][0]].append(rec)
    keys = sorted(buckets)
    out: list[dict] = []
    i = 0
    while len(out) < n and any(buckets[k] for k in keys):
        k = keys[i % len(keys)]
        if buckets[k]:
            out.append(buckets[k].pop(0))
        i += 1
        if i > 1000:
            break
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", default=SRC)
    ap.add_argument("--db", default=DB, help="目标库（可指向副本做试验）")
    ap.add_argument("--min-df", type=int, default=1, help="prefix/suffix 建档门槛（模板部件允许 df=1）")
    ap.add_argument("--root-min-df", type=int, default=1, help="root 建档门槛（模板部件允许 df=1）")
    ap.add_argument(
        "--df1-bound-only",
        action="store_true",
        help="df 不到门槛的部件只允许「不在 WordNet 词表」的黏着形式（挡整词，放黏着词根/词缀）",
    )
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--no-create", action="store_true",
                    help="只发布，不新建 entries（DXK-72 任务2：补条目由 fill_gap_parts2 负责）")
    ap.add_argument("--check", type=int, default=20)
    ap.add_argument("--out", default=os.path.join(ROOT, "_work", "publish_templates.json"))
    args = ap.parse_args()
    if not (args.apply or args.dry_run):
        args.dry_run = True

    rows = [json.loads(l) for l in open(args.file, encoding="utf-8") if l.strip()]
    rows = [
        {"word": r["word"].lower(), "parts": [str(x).strip().lower() for x in r["parts"]]}
        for r in rows
    ]
    con = sqlite3.connect(args.db, timeout=30)
    con.row_factory = sqlite3.Row
    master = load_master()
    p = plan(
        con,
        rows,
        args.min_df,
        args.root_min_df,
        args.df1_bound_only,
        master,
        create_entries=not args.no_create,
    )
    if args.no_create:
        p["create"] = []

    by_type = collections.Counter(e["type"] for e in p["create"])
    report = {
        "source": os.path.relpath(args.file, ROOT).replace("\\", "/"),
        "rows": len(rows),
        "min_df": args.min_df,
        "root_min_df": args.root_min_df,
        "df1_bound_only": args.df1_bound_only,
        "master_words": len(master),
        "entries_new": len(p["create"]),
        "entries_new_by_type": dict(by_type),
        "entries_new_df1_roots": p["df1_roots"],
        "words_now": p["words_now"],
        "publishable": len(p["pub"]),
        "words_after": p["words_now"] + len(p["pub"]),
        "blocked": dict(p["stats"]),
        "blocked_df1_only_words": p["blocked_df1_only"],
        "blocked_forms": len(p["blocked_forms"]),
        "top_blocked_parts": [
            {"part": k, "blocked_words": v, "df": p["df"][k], "type": p["gtype"].get(k)}
            for k, v in p["blocked_part"].most_common(20)
        ],
        "blocked_parts_df_ge_2": [
            {"part": k, "blocked_words": p["blocked_part"][k], "df": p["df"][k], "type": p["gtype"].get(k)}
            for k in sorted(p["blocked_part"], key=lambda x: -p["blocked_part"][x])
            if p["df"][k] >= 2
        ][:20],
    }

    checks = selfcheck(con, p, args.check)
    report["selfcheck"] = [
        {
            "word": c["word"],
            "parts": ["%s(%s)" % (x["surface"], x["type"]) for x in c["parts"]],
            "root": c["root_id"],
            "evidence": "template",
        }
        for c in checks
    ]

    if args.apply:
        report["backup"] = os.path.relpath(backup_db(args.db), ROOT).replace("\\", "/")
        report.update(apply(con, p))
        report["words_after"] = con.execute("select count(*) from words").fetchone()[0]
        report["entries_after"] = con.execute("select count(*) from entries").fetchone()[0]

    con.close()
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print(json.dumps({k: report[k] for k in report if k != "selfcheck"}, ensure_ascii=False, indent=2))
    print("\n--- selfcheck ---")
    for c in report["selfcheck"]:
        print("%-20s %-40s root=%s" % (c["word"], " + ".join(c["parts"]), c["root"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
