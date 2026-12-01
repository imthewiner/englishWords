"""DXK-74 ②：清理本轮新建词素类型 + 重建本轮词的切分（DXK-74 巡检要求）。

口径（2026-12-01 巡检定）：
  1. 类型只认两个证据源：etymology_en 构词式的连字符（`after-`→prefix、`-kin`/`-ability`→suffix、
     无连字符→root），加 kaikki 词缀白名单（prefix 2,353 / suffix 1,459）。
  2. 位置推断只在无原文的路径保留；自由词且无连字符一律 root，不看位置。
  3. 不删条目：改类型 → 重跑切分 → 重建 morphemes_json 与 word_parts；被早期已发布词引用的只加同形角色、不改原条目。
  4. 只动本轮新建条目（source=dxk74_text_parts / dxk74_polyvalent）与本轮发布词（word id > 12,498）。

用法：
  python scripts/cleanup_entry_types.py --dry-run
  python scripts/cleanup_entry_types.py --apply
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
WHITELIST = os.path.join(ROOT, "_work", "affix_whitelist.json")
MASTER = os.path.join(ROOT, "data", "wordlists", "master.txt")
BACKUP_DIR = os.path.join(ROOT, "_work", "backups")
OUT = os.path.join(ROOT, "data", "reports", "entry_type_cleanup.json")
CUTOFF = 12498  # pre-round max(words.id)，见 _work/rollback_split.json 同源
COMPOSE_RE = re.compile(
    r"[A-Za-z\u00c0-\u024f][A-Za-z\u00c0-\u024f\-]*"
    r"(?:\s*\+\s*-?[A-Za-z\u00c0-\u024f][A-Za-z\u00c0-\u024f\-]*)+"
)


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def norm(s: str) -> str:
    return re.sub(r"[^a-z]", "", str(s or "").lower())


def expr_roles(txt: str, word: str) -> dict[str, str]:
    """从原文构词式取 form→role；只认拼接全等的表达式。"""
    out: dict[str, str] = {}
    for m in COMPOSE_RE.finditer(txt or ""):
        toks = [x.strip() for x in m.group(0).split("+")]
        parts = [norm(x) for x in toks]
        if not parts or any(not p for p in parts) or "".join(parts) != norm(word):
            continue
        for tok, p in zip(toks, parts):
            lead = tok.startswith("-")
            trail = tok.endswith("-")
            role = "prefix" if trail and not lead else "suffix" if lead and not trail else "root"
            out.setdefault(p, role)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--db", default=DB)
    args = ap.parse_args()
    if not (args.apply or args.dry_run):
        args.dry_run = True

    master = {l.strip().lower() for l in open(MASTER, encoding="utf-8", errors="replace") if l.strip()}
    wl = json.load(open(WHITELIST, encoding="utf-8"))["counts"]
    P, S = set(wl.get("prefix") or {}), set(wl.get("suffix") or {})

    con = sqlite3.connect(args.db, timeout=60)
    con.row_factory = sqlite3.Row
    ent_rows = list(con.execute("select id,type,form,coalesce(extra_json,'') x from entries"))
    by_form: dict[str, dict[str, str]] = collections.defaultdict(dict)  # form -> type -> id
    for r in ent_rows:
        by_form[norm(r["form"])][r["type"]] = r["id"]
    used_ids = {r["id"] for r in ent_rows}

    def free_id(base: str) -> str:
        cand, i = base, 2
        while cand in used_ids:
            cand = "%s%d" % (base, i)
            i += 1
        used_ids.add(cand)
        return cand

    round_ids = {r["id"] for r in ent_rows
                 if '"dxk74_text_parts"' in r["x"] or '"dxk74_polyvalent"' in r["x"]}

    words = list(con.execute("select id,word,root_id,coalesce(added_by,'') added_by from words"))
    etym = {}
    for r in con.execute("select word,etymology_en from research where etymology_en is not null and etymology_en!=''"):
        etym[str(r["word"]).lower()] = r["etymology_en"]
    mjmap: dict[str, list] = {}
    for r in con.execute("select word, coalesce(morphemes_json,'[]') mj from research"):
        try:
            mjmap[str(r["word"]).lower()] = json.loads(r["mj"] or "[]")
        except Exception:
            mjmap[str(r["word"]).lower()] = []
    parts = collections.defaultdict(list)
    for r in con.execute("select word_id,seq,surface,kind,morpheme_id from word_parts order by word_id,seq"):
        parts[r["word_id"]].append({"surface": r["surface"], "kind": r["kind"], "id": r["morpheme_id"]})

    # ---- 1. 条目级类型判定 ----
    ev = collections.defaultdict(collections.Counter)
    for wid, w in ((r["id"], str(r["word"]).lower()) for r in words):
        roles = expr_roles(etym.get(w, ""), w)
        for form, role in roles.items():
            ev[form][role] += 1

    def propose(form: str) -> str | None:
        # 自由词（len>=3）的 root 条目不改；词缀角色走同形副本，避免把 -ion/-able 这类整词改成后缀
        if len(form) >= 3 and form in master:
            return "root"
        c = ev.get(form)
        if c:
            # 构词式里的连字符/裸写优先：after-→prefix、-kin→suffix、裸写→root
            pref, suf, root = c["prefix"], c["suffix"], c["root"]
            if pref or suf:
                return "prefix" if pref >= suf else "suffix"
            if root:
                return "root"
        if form in P and form not in S:
            return "prefix"
        if form in S and form not in P:
            return "suffix"
        return None

    # 早期已发布词（id<=cutoff）引用到的条目：不改类型，改走角色副本
    old_ref = {r["id"] for r in con.execute(
        "select distinct morpheme_id id from word_parts where word_id<=? and morpheme_id is not null", (CUTOFF,))}

    changes = []
    skipped_dep = []
    for eid in sorted(round_ids):
        row = next(r for r in ent_rows if r["id"] == eid)
        form, cur = norm(row["form"]), row["type"]
        new = propose(form)
        if not new or new == cur:
            continue
        if eid in old_ref:
            skipped_dep.append({"id": eid, "form": form, "from": cur, "to": new})
            continue
        changes.append({"id": eid, "form": form, "from": cur, "to": new,
                        "evidence": dict(ev.get(form, {}))})
    chg_dir = collections.Counter("%s→%s" % (c["from"], c["to"]) for c in changes)

    # ---- 2. 重建本轮词的切分 ----
    create: list[dict] = []
    rebuilt: list[dict] = []
    failed = collections.Counter()
    part_dirs = collections.Counter()
    age_dirs = collections.Counter()
    for r in words:
        wid, w = r["id"], str(r["word"]).lower()
        if r["added_by"] == "seed":
            continue
        ps = parts.get(wid) or []
        if not ps:
            failed["无切分"] += 1
            continue
        roles = expr_roles(etym.get(w, ""), w)
        new_parts = []
        for p in ps:
            f = norm(p["surface"])
            cur = p["kind"]
            # 只按本条原文构词式里的角色改；展开段（不在构词式内）一律保持原角色
            want = roles[f] if f in roles else cur

            eid = by_form.get(f, {}).get(want)
            if eid is None:
                # 需要的角色不存在：有证据才补同形角色；单字母/无证据不补
                if len(f) < 2:
                    new_parts.append(p)
                    continue
                if want == "root" and len(f) >= 3 and f in master and f not in (P | S):
                    new_id = free_id(f + ".root")
                    create.append({"id": new_id, "form": f, "type": "root",
                                   "why": "free_word_root"})
                    by_form[f]["root"] = new_id
                    eid = new_id
                elif want == "prefix" and f in P:
                    new_id = free_id(f + ".prefix")
                    create.append({"id": new_id, "form": f, "type": "prefix", "why": "whitelist_prefix"})
                    by_form[f]["prefix"] = new_id
                    eid = new_id
                elif want == "suffix" and f in S:
                    new_id = free_id(f + ".suffix")
                    create.append({"id": new_id, "form": f, "type": "suffix", "why": "whitelist_suffix"})
                    by_form[f]["suffix"] = new_id
                    eid = new_id
                else:
                    # 没有角色条目：保留原 id/kind，不改
                    new_parts.append(p)
                    continue
            new_parts.append({"surface": p["surface"], "kind": want, "id": eid})
        if not any(p["kind"] == "root" for p in new_parts):
            failed["无 root"] += 1      # 不硬造 root，保持原词不动
            continue
        if "".join(p["surface"] for p in new_parts) != str(r["word"]).lower():
            failed["拼接不符"] += 1
            continue
        if any(not p.get("id") for p in new_parts):
            failed["部件缺 id"] += 1
            continue
        for a, b in zip(ps, new_parts):
            if a["kind"] != b["kind"]:
                part_dirs["%s→%s" % (a["kind"], b["kind"])] += 1
                age_dirs[("old" if wid <= CUTOFF else "new") + ":" + "%s→%s" % (a["kind"], b["kind"])] += 1
        diff = any(a["kind"] != b["kind"] or a["id"] != b["id"] for a, b in zip(ps, new_parts))
        mj = mjmap.get(w) or []
        mj_diff = (len(mj) != len(new_parts)) or any(
            norm(x.get("surface", "")) != norm(y["surface"])
            or x.get("type") != y["kind"] or x.get("id") != y["id"]
            for x, y in zip(mj, new_parts))
        if diff or mj_diff:
            rebuilt.append({"word": r["word"], "parts": new_parts})

    out = {
        "generated_at": now(),
        "dry_run": not args.apply,
        "round_entries": len(round_ids),
        "type_changes": len(changes),
        "by_direction": dict(chg_dir),
        "changes_sample": changes[:30],
        "skipped_dependency": len(skipped_dep),
        "skipped_dependency_sample": skipped_dep[:20],
        "role_entries_to_create": len(create),
        "role_entries_sample": create[:20],
        "words_total": len(words),
        "words_rebuilt": len(rebuilt),
        "rebuilt_sample": [{"word": x["word"],
                            "parts": [(p["surface"], p["kind"]) for p in x["parts"]]}
                           for x in rebuilt[:20]],
        "failed": dict(failed),
        "part_kind_changes": dict(part_dirs.most_common()),
        "by_age": dict(age_dirs.most_common()),
    }

    if args.apply:
        os.makedirs(BACKUP_DIR, exist_ok=True)
        bak = os.path.join(BACKUP_DIR, "etymology.db.bak-" + datetime.now().strftime("%Y%m%d-%H%M%S") + "-pre-retype")
        shutil.copy2(args.db, bak)
        out["backup"] = os.path.relpath(bak, ROOT).replace("\\", "/")
        ts = now()
        for c in changes:
            con.execute("update entries set type=?, updated_at=? where id=?", (c["to"], ts, c["id"]))
            by_form[c["form"]].pop(c["from"], None)
            by_form[c["form"]][c["to"]] = c["id"]
            con.execute(
                "insert into admin_log(action,target,detail,created_at) values(?,?,?,?)",
                ("entries.retype", "entries#%s" % c["id"],
                 "%s %s→%s evidence=%s" % (c["form"], c["from"], c["to"],
                                           json.dumps(c["evidence"], ensure_ascii=False)), ts))
        for e in create:
            if con.execute("select 1 from entries where id=?", (e["id"],)).fetchone():
                continue
            con.execute(
                "insert into entries(id,type,form,display,meaning_zh,meaning_en,language,etymon,"
                "uncertain,extra_json,family_count,status,updated_at) "
                "values(?,?,?,?,'','','',null,0,?,0,'published',?)",
                (e["id"], e["type"], e["form"], e["form"],
                 json.dumps({"source": "dxk74_role_entry", "provenance": e["why"],
                             "note": "按连字符或 kaikki 白名单补同形角色"}, ensure_ascii=False), ts))
        for rec in rebuilt:
            wid = con.execute("select id from words where word=?", (rec["word"],)).fetchone()[0]
            mj = []
            for seq, p in enumerate(rec["parts"]):
                con.execute("update word_parts set morpheme_id=?, kind=? where word_id=? and seq=?",
                            (p["id"], p["kind"], wid, seq))
                mj.append({"surface": p["surface"], "id": p["id"], "type": p["kind"], "from": "retype"})
            root_id = max((p for p in rec["parts"] if p["kind"] == "root"),
                          key=lambda x: len(x["surface"]))["id"]
            con.execute("update words set root_id=? where id=?", (root_id, wid))
            con.execute("update research set morphemes_json=?, root_id=?, updated_at=? where word=?",
                        (json.dumps(mj, ensure_ascii=False), root_id, ts, rec["word"]))
        # 类型改动与旧引用对齐：kind 与条目类型不一致的行，能改则改；改后无 root 则补同形旧角色
        fixed_rows = 0
        touched = set()
        mism = list(con.execute(
            "select p.word_id, p.seq, p.surface, p.kind, e.id eid, e.type etype, e.form eform "
            "from word_parts p join entries e on e.id=p.morpheme_id "
            "where p.kind<>e.type and p.kind in ('prefix','suffix','root','letter') order by p.word_id, p.seq"))
        for murl in mism:
            wid = murl["word_id"]
            kinds = [r[0] for r in con.execute("select kind from word_parts where word_id=?", (wid,))]
            new_kinds = list(kinds)
            seqs = {r[0]: i for i, r in enumerate(con.execute("select seq from word_parts where word_id=? order by seq", (wid,)))}
            idx = seqs.get(murl["seq"])
            if idx is None:
                continue
            new_kinds[idx] = murl["etype"]
            if murl["kind"] == "root" and murl["etype"] in ("prefix", "suffix"):
                # 旧 root 角色另建同形条目，避免词丢 root
                f = norm(murl["eform"])
                sid = by_form.get(f, {}).get("root")
                if not sid:
                    sid = free_id(f + ".root")
                    create.append({"id": sid, "form": f, "type": "root", "why": "keep_old_root"})
                    by_form[f]["root"] = sid
                    con.execute(
                        "insert into entries(id,type,form,display,meaning_zh,meaning_en,language,etymon,"
                        "uncertain,extra_json,family_count,status,updated_at) "
                        "values(?,?,?,?,'','','',null,0,?,0,'published',?)",
                        (sid, "root", f, f,
                         json.dumps({"source": "dxk74_role_entry", "provenance": "keep_old_root"}, ensure_ascii=False), ts))
                con.execute("update word_parts set morpheme_id=? where word_id=? and seq=?", (sid, wid, murl["seq"]))
            else:
                con.execute("update word_parts set kind=? where word_id=? and seq=?", (murl["etype"], wid, murl["seq"]))
            fixed_rows += 1
            touched.add(wid)
        for wid in touched:
            wrow = con.execute("select word from words where id=?", (wid,)).fetchone()
            if not wrow:
                continue
            ps = [{"surface": r[0], "kind": r[1], "id": r[2]} for r in con.execute(
                "select surface,kind,morpheme_id from word_parts where word_id=? order by seq", (wid,))]
            rk = [p for p in ps if p["kind"] == "root"]
            if rk:
                con.execute("update words set root_id=? where id=?", (max(rk, key=lambda x: len(x["surface"]))["id"], wid))
            con.execute("update research set morphemes_json=?, updated_at=? where word=?",
                        (json.dumps([{"surface": p["surface"], "id": p["id"], "type": p["kind"], "from": "retype"} for p in ps],
                                    ensure_ascii=False), ts, wrow[0]))
        out["alignment_fixed_rows"] = fixed_rows
        mids = {p["id"] for rec in rebuilt for p in rec["parts"]} | {e["id"] for e in create}
        for mid in mids:
            con.execute("update entries set family_count=(select count(distinct word_id) from word_parts "
                        "where morpheme_id=entries.id) where id=?", (mid,))
        con.execute(
            "insert into admin_log(action,target,detail,created_at) values(?,?,?,?)",
            ("entries.retype_batch", "batch",
             "改类型 %d 条 %s；补角色条目 %d；重建切分 %d 词"
             % (len(changes), json.dumps(dict(chg_dir), ensure_ascii=False), len(create), len(rebuilt)), ts))
        con.commit()
        out["applied_changes"] = len(changes)
        out["applied_roles"] = len(create)
        out["applied_rebuilt"] = len(rebuilt)

    con.close()
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8", newline="\n") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    print(json.dumps({k: out[k] for k in
                      ("dry_run", "round_entries", "type_changes", "by_direction",
                       "skipped_dependency", "role_entries_to_create", "words_rebuilt", "failed",
                       "applied_changes", "applied_roles", "applied_rebuilt") if k in out},
                     ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
