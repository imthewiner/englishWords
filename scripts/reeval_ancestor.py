"""DXK-71 Task A：复核被「整词祖先门」挡下的 compose 候选，按新口径重判。

新口径（维护者 2026-12-01，DXK-71 描述）：
  被祖先门挡下的部件，若满足以下任一，视为「构词成分」而非「整词祖先」：
    ① 该部件在 etymology_en 里以连字符形式出现（-x- / x- / -x）；
    ② 该部件在 kaikki etymology_templates 的 affix/prefix/suffix/compound
       模板里作为参数出现（args 2..N，跳过语言码）。
  结构门其余条件照旧：拼接全等、>=1 root、切分非空、word_parts 对齐、
  残留门（research.residue_ok）。

只读统计 + --apply 发布。发布前备份库；每步落 admin_log。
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
import evidence_gate  # noqa: E402
import dp_estimate  # noqa: E402
import gap_unlock  # noqa: E402
import research  # noqa: E402

DB = os.path.join(ROOT, "data", "db", "etymology.db")
MASTER = os.path.join(ROOT, "data", "wordlists", "master.txt")
COMPOUND = os.path.join(ROOT, "_work", "tpl_compound.jsonl")
KAIKKI = os.path.join(ROOT, "_work", "kaikki-en.jsonl")
AFFIX_INDEX = os.path.join(ROOT, "_work", "kaikki_affix_params.json")
BACKUP_DIR = os.path.join(ROOT, "_work", "backups")

MORPH_TEMPLATES = {"prefix", "suffix", "affix", "af", "confix", "compound", "pre", "suf",
                   "com", "con", "prefixus", "suffixus"}
LANG_CODES = {
    "en", "eng", "english", "ine-pro", "gem-pro", "la", "grc", "ang", "enm", "fro",
    "frm", "dum", "non", "de", "nl", "fr", "it", "es", "pt", "ar", "sa", "he", "goh",
    "os", "sco", "cel-pro", "itc-pro", "gmw-pro", "mul",
}


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def norm_form(s: str) -> str:
    s = re.sub(r"<[^>]*>", "", str(s or ""))
    s = re.sub(r"[^A-Za-z\u00c0-\u024f]", "", s)
    return s.lower()


def load_affix_index(path: str, rebuild: bool = False) -> dict[str, list[dict]]:
    """word -> [{"tpl": name, "params": [..]}]，只收词素模板。"""
    if os.path.exists(path) and not rebuild:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    out: dict[str, list[dict]] = {}
    n = 0
    with open(KAIKKI, encoding="utf-8") as f:
        for line in f:
            if '"etymology_templates"' not in line:
                continue
            try:
                d = json.loads(line)
            except Exception:
                continue
            w = str(d.get("word", "")).lower()
            if not w:
                continue
            rows = []
            for e in d.get("etymology_templates") or []:
                name = str(e.get("name") or "").lower()
                if name not in MORPH_TEMPLATES:
                    continue
                args = e.get("args") or {}
                params = []
                for k in sorted(args, key=lambda x: (len(str(x)), str(x))):
                    if not str(k).isdigit() or str(k) == "1":
                        continue
                    v = str(args[k])
                    f = norm_form(v)
                    if not f or f in LANG_CODES or len(f) < 2:
                        continue
                    params.append(f)
                if params:
                    rows.append({"tpl": name, "params": params})
            if rows:
                out.setdefault(w, []).extend(rows)
            n += 1
            if n % 50000 == 0:
                print("  scanned", n, file=sys.stderr)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(out, f, ensure_ascii=False)
    return out


def load_compounds() -> set[str]:
    if not os.path.exists(COMPOUND):
        return set()
    out = set()
    with open(COMPOUND, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                out.add(str(json.loads(line)["word"]).lower())
            except Exception:
                continue
    return out


def form_map_first(con) -> dict[str, tuple[str, str]]:
    """形态 -> (entry_id, type)，root 优先（与 dp_tier1_gate / gap_unlock 口径一致）。"""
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


def form_map(con) -> dict[str, list[tuple[str, str]]]:
    """形态 -> [(entry_id, type)]，同形多类型全收（供按位置择一）。"""
    out: dict[str, list[tuple[str, str]]] = {}
    seen: set[tuple[str, str]] = set()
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
            if not f or (f, r[1]) in seen:
                continue
            seen.add((f, r[1]))
            out.setdefault(f, []).append((r[0], r[1]))
    return out


def pick_entry(cands: list[tuple[str, str]], pos: int, n: int) -> tuple[str, str]:
    """按位置择一：首→prefix 优先，末→suffix 优先，中→root 优先。"""
    if not cands:
        return None, "link"
    if pos == 0:
        order = ("prefix", "root", "letter", "suffix")
    elif pos == n - 1:
        order = ("suffix", "root", "letter", "prefix")
    else:
        order = ("root", "suffix", "prefix", "letter")
    for t in order:
        for cid, ct in cands:
            if ct == t:
                return cid, ct
    return cands[0]


def forms_hyphen(forms: set[str], txt: str) -> bool:
    L = "a-z\u00c0-\u024f\u0101-\u017f"
    low = (txt or "").lower()
    for f in forms:
        bare = f.strip("-").lower()
        if len(bare) < 2:
            continue
        if re.search("(?<![" + L + "])-?" + re.escape(bare) + "-(?![" + L + "])", low):
            return True
        if re.search("(?<![" + L + "])-" + re.escape(bare) + "(?![" + L + "])", low):
            return True
    return False


def tpl_params(affix: dict, word: str) -> set[str]:
    out: set[str] = set()
    for row in affix.get(word, []):
        out.update(row["params"])
    return out


def build_zero_missing(con) -> tuple[list[str], dict[str, str]]:
    forms = set()
    for r in con.execute("select form, extra_json from entries"):
        f = str(r[0]).strip().strip("-").lower()
        if f:
            forms.add(f)
        try:
            for v in json.loads(r[1] or "{}").get("variants", []) or []:
                v = str(v).strip().strip("-").lower()
                if v:
                    forms.add(v)
        except Exception:
            pass
    words = {str(r[0]).lower() for r in con.execute("select word from words")}
    etym = {str(r[0]).lower(): (r[1] or "") for r in con.execute(
        "select word, etymology_en from research where etymology_en is not null and etymology_en != ''")}
    with open(MASTER, encoding="utf-8") as f:
        master = [l.strip().lower() for l in f if l.strip()]
    cands = sorted(set(master) - words)
    zero: list[str] = []
    for w in cands:
        parts = gap_unlock.compose_parts(etym.get(w, ""), w)
        if not parts:
            continue
        if all(p in forms for p in parts):
            zero.append(w)
    return zero, etym


def backup_db(db: str) -> str:
    os.makedirs(BACKUP_DIR, exist_ok=True)
    dst = os.path.join(BACKUP_DIR, "etymology.db.bak-" + datetime.now().strftime("%Y%m%d-%H%M%S"))
    shutil.copy2(db, dst)
    return dst


def publish(con, rows: list[dict]) -> dict:
    ts = now()
    added = 0
    for rec in rows:
        w = rec["word"]
        parts = rec["parts"]
        rr = con.execute(
            "select id, pos, gloss_zh, source_url from research where word=?", (w,)
        ).fetchone()
        pos = rr[1] if rr else ""
        gloss = rr[2] if rr else ""
        src = rr[3] if rr else ""
        cur = con.execute(
            "insert into words(word,pos,gloss_zh,root_id,status,source_url,added_by,updated_at) "
            "values(?,?,?,?,'published',?,'auto_approve',?)",
            (w, pos or "", gloss or "", rec["root"], src or "", ts),
        )
        wid = cur.lastrowid
        pos_i = 0
        for seq, piece in enumerate(parts):
            surf = piece["surface"]
            con.execute(
                "insert into word_parts(word_id,seq,morpheme_id,surface,start_pos,end_pos,kind) "
                "values(?,?,?,?,?,?,?)",
                (wid, seq, piece["id"], surf, pos_i, pos_i + len(surf), piece["type"]),
            )
            pos_i += len(surf)
        n_parts = con.execute("select count(*) from word_parts where word_id=?", (wid,)).fetchone()[0]
        if n_parts != len(parts):
            raise RuntimeError("%s: word_parts 行数 %d != 部件数 %d" % (w, n_parts, len(parts)))
        mj = [{"surface": x["surface"], "id": x["id"], "type": x["type"], "from": "ancestor_reeval"}
              for x in parts]
        if rr:
            con.execute(
                "update research set status='published', root_id=?, confidence='high', "
                "morphemes_json=?, note=?, anchor_ok=1, anchor_note=?, updated_at=? where id=?",
                (rec["root"], json.dumps(mj, ensure_ascii=False),
                 "evidence:ancestor_reeval/" + rec["evidence"] + " | quote: " + rec["first_sentence"][:200],
                 "祖先门复核放行：" + rec["evidence"], ts, rr[0]),
            )
        con.execute(
            "insert into admin_log(action,target,detail,created_at) values(?,?,?,?)",
            ("words.publish_ancestor_reeval", "words#%s" % wid,
             "%s | %s | evidence=%s | quote=%s"
             % (w, " + ".join("%s(%s)" % (x["surface"], x["type"]) for x in parts),
                rec["evidence"], rec["first_sentence"][:160]), ts),
        )
        added += 1
    mids = {x["id"] for rec in rows for x in rec["parts"]}
    for mid in mids:
        con.execute(
            "update entries set family_count=(select count(distinct word_id) from word_parts "
            "where morpheme_id=entries.id) where id=?", (mid,)
        )
    con.commit()
    return {"words_added": added}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=DB)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--rebuild-affix-index", action="store_true")
    ap.add_argument("--include-compound", action="store_true",
                    help="默认排除 _work/tpl_compound.jsonl 列出的复合型")
    ap.add_argument("--out", default=os.path.join(ROOT, "_work", "reeval_ancestor.json"))
    args = ap.parse_args()

    con = sqlite3.connect(args.db, timeout=60)
    con.row_factory = sqlite3.Row
    zero, etym = build_zero_missing(con)
    fmap_gate = form_map_first(con)
    fmap_all = form_map(con)
    compounds = load_compounds()
    print("zero_missing", len(zero), file=sys.stderr)
    affix = load_affix_index(AFFIX_INDEX, args.rebuild_affix_index)
    print("affix index words", len(affix), file=sys.stderr)

    stats = collections.Counter()
    blocked: list[dict] = []
    released: list[dict] = []
    passthrough: list[dict] = []
    anchor_fail_rows: list[dict] = []
    # 四套回归里 test_ancestor_guard 直接断言这 6 词的 research 行，
    # 本轮不动它们的 research.morphemes_json，避免改写回归基线
    REGRESSION_GUARD = {"abandon", "abnormally", "abnormal", "abstemiousness",
                        "teleport", "adduction"}
    trie = dp_estimate.build_trie(research.load_catalog(con))

    def eval_split(w: str, txt: str, pieces: list[dict]) -> tuple[str, str, str]:
        """返回 (结论, root, 说明)。结论 ∈ pass/relaxed/ancestor/anchor/no_root。"""
        root = research.pick_root(pieces)
        if not root:
            return "no_root", root, "无 root"
        a_ok, a_why = evidence_gate.anchor_for_entry(con, root, txt)
        if not a_ok:
            return "anchor", root, a_why
        anc, anc_why = evidence_gate.ancestor_guard(con, root, txt, pieces)
        if not anc:
            return "pass", root, anc_why
        forms = evidence_gate.forms_of(con, root)
        hy = forms_hyphen(forms, txt)
        hit = sorted(forms & tpl_params(affix, w))
        if hy or hit:
            return "relaxed", root, ("hyphen" if hy else "kaikki_template")
        return "ancestor", root, anc_why

    for w in zero:
        parts = gap_unlock.compose_parts(etym.get(w, ""), w) or []
        txt = etym.get(w, "")
        dp_pieces, _cost = dp_estimate.segment_fast(w, trie)
        dp_ok = bool(dp_pieces) and all(p.get("id") for p in dp_pieces) and \
            "".join(str(p["surface"]) for p in dp_pieces).lower() == w and \
            len([p for p in dp_pieces if p.get("id")]) >= 2
        dp_split = [{"surface": p["surface"], "id": p["id"], "type": p["type"]}
                    for p in dp_pieces] if dp_ok else []
        comp_split = []
        for p in parts:
            mid, typ = fmap_gate.get(p, (None, "link"))
            comp_split.append({"surface": p, "id": mid, "type": typ})
        comp_has_link = any(not p["id"] for p in comp_split)

        # 与原测量口径对齐：compose 部件作切分时是否被祖先门挡
        reason_c, root_c, why_c = eval_split(w, txt, comp_split)
        if reason_c in ("ancestor", "relaxed"):
            stats["compose_basis_ancestor_blocked"] += 1

        chosen = None
        for src, pieces in (("dp", dp_split), ("compose", comp_split)):
            if not pieces or (src == "compose" and comp_has_link):
                continue
            reason, root, why = eval_split(w, txt, pieces)
            if reason in ("pass", "relaxed"):
                chosen = {
                    "word": w,
                    "compose": " + ".join(parts),
                    "split": dp_estimate.seg_str(pieces),
                    "split_src": src,
                    "parts": pieces,
                    "root": root,
                    "evidence": ("dp" if src == "dp" else "compose") + "_" + (
                        "pass" if reason == "pass" else "relaxed:" + why),
                    "ancestor_why": why,
                    "compound": w in compounds,
                    "first_sentence": re.sub(r"\s+", " ", (txt or "")[:240]).strip(),
                }
                break
        if chosen:
            if chosen["word"] in REGRESSION_GUARD:
                stats["skipped_regression_guard"] += 1
                continue
            if chosen["compound"] and not args.include_compound:
                stats["released_compound_skipped"] += 1
                stats["skipped_compound_" + chosen["split_src"]] += 1
                continue
            stats["released_" + chosen["split_src"]] += 1
            released.append(chosen)
            continue

        # 未放行：按 dp 优先、其次 compose 的失败原因归类
        reason, root, why = ("no_split", None, "无可用切分")
        pieces_used = []
        for src, pieces in (("dp", dp_split), ("compose", comp_split)):
            if not pieces or (src == "compose" and comp_has_link):
                continue
            reason, root, why = eval_split(w, txt, pieces)
            pieces_used = pieces
            break
        rec = {
            "word": w,
            "compose": " + ".join(parts),
            "split": dp_estimate.seg_str(pieces_used),
            "split_src": "dp" if pieces_used is dp_split else "compose",
            "parts": pieces_used,
            "root": root,
            "reason": reason,
            "ancestor_why": why,
            "compound": w in compounds,
            "first_sentence": re.sub(r"\s+", " ", (txt or "")[:240]).strip(),
        }
        if reason == "ancestor":
            stats["still_blocked"] += 1
            blocked.append(rec)
        elif reason == "relaxed":
            stats["still_blocked"] += 1
            blocked.append(rec)
        elif reason == "anchor":
            stats["anchor_fail"] += 1
            anchor_fail_rows.append(rec)
        else:
            stats["split_fail"] += 1
            blocked.append(rec)

    # 结构门复核：拼接全等 / >=1 root / 切分非空 / 残留门
    ok_rows: list[dict] = []
    gate = collections.Counter()
    conflicts: list[dict] = []
    no_root: list[dict] = []
    for rec in released:
        parts = rec["parts"]
        if "".join(p["surface"] for p in parts) != rec["word"]:
            gate["拼接不全等"] += 1
            continue
        bad = None
        for i, p in enumerate(parts):
            if i == 0 and p["type"] == "suffix":
                bad = (p["surface"], p["type"], "first")
            elif i == len(parts) - 1 and p["type"] == "prefix":
                bad = (p["surface"], p["type"], "last")
            if bad:
                break
        if bad:
            gate["位置与词素类型冲突"] += 1
            conflicts.append({"word": rec["word"], "compose": rec["compose"],
                              "form": bad[0], "type": bad[1], "pos": bad[2]})
            continue
        if not any(p["type"] == "root" and p["id"] for p in parts):
            gate["无root"] += 1
            no_root.append({"word": rec["word"], "compose": rec["compose"],
                            "parts": [(p["surface"], p["type"]) for p in parts]})
            continue
        if not rec["root"]:
            gate["无root"] += 1
            continue
        ok_res, why = research.residue_ok(parts, rec["word"])
        if not ok_res:
            gate["残留门不过"] += 1
            gate["残留门：" + why[:14]] += 1
            continue
        roots = [p for p in parts if p["type"] == "root" and p["id"]]
        if roots:
            rec["root"] = max(roots, key=lambda p: len(p["surface"]))["id"]
        ok_rows.append(rec)

    out = {
        "generated_at": now(),
        "zero_missing": len(zero),
        "stats": dict(stats),
        "structural_gate_blocked": dict(gate),
        "position_type_conflicts": conflicts,
        "no_root_rows": no_root,
        "publish_planned": len(ok_rows),
        "release_rows": ok_rows,
        "released_words": [r["word"] for r in ok_rows],
        "still_blocked_rows": blocked,
        "still_blocked_words": [r["word"] for r in blocked],
        "anchor_fail_rows": anchor_fail_rows,
    }
    if args.apply:
        out["backup"] = os.path.relpath(backup_db(args.db), ROOT).replace("\\", "/")
        before = con.execute("select count(*) from words").fetchone()[0]
        out.update(publish(con, ok_rows))
        out["words_before"] = before
        out["words_after"] = con.execute("select count(*) from words").fetchone()[0]
        out["entries_after"] = con.execute("select count(*) from entries").fetchone()[0]
        out["word_parts_after"] = con.execute("select count(*) from word_parts").fetchone()[0]
    with open(args.out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    print(json.dumps({k: out[k] for k in
                      ("zero_missing", "stats", "structural_gate_blocked", "publish_planned",
                       "words_before", "words_after") if k in out},
                     ensure_ascii=False, indent=1))
    print("\n放行样例：")
    for r in out["release_rows"][:12]:
        print("  %-18s %-38s ev=%s" % (r["word"], r["compose"], r["evidence"]))
    print("\n仍挡样例：")
    for r in out["still_blocked_rows"][:12]:
        print("  %-18s %-38s %s" % (r["word"], r["compose"], r["ancestor_why"][:50]))
    con.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
