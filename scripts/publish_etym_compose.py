"""DXK-70 E 阶段：只发「词源构词式全等」的词（Tier 1），拒绝 etymon-only。

证据口径（维护者 2026-12-01 定）：
  etymology_en 原文里自己写出的构词式 `A + B + …`，拼接后等于该词，
  且与 DP 切分**逐段一致**（段数、顺序、每段词面全同）。
  这是 Wiktionary 写出来的拆分，不是 DP 猜的；etymon-only 不接受。

结构门（照旧，逐条硬判）：
  1) 部件全部在 entries（DP catalog 只来自 entries，故零残留即等价）
  2) 部件拼接 === 单词
  3) ≥1 root
  4) morphemes_json 非空
  5) word_parts 行数 = 部件数
  6) 残留在位（research.residue_ok）

边界：
  - 不动已发布 words 与 seed
  - 复合型（`_work/tpl_compound.jsonl` 列出的词）不进 words
  - 缺部件按位置补条目，provenance=etymology_expression，允许 df=1
  - 单写库；--apply 前先备份

用法：
  python scripts/publish_etym_compose.py --dry-run
  python scripts/publish_etym_compose.py --dry-run --sample 40
  python scripts/publish_etym_compose.py --apply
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
import time
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import research  # noqa: E402

DB = os.path.join(ROOT, "data", "db", "etymology.db")
MASTER = os.path.join(ROOT, "data", "wordlists", "master.txt")
COMPOUND = os.path.join(ROOT, "_work", "tpl_compound.jsonl")
BACKUP_DIR = os.path.join(ROOT, "_work", "backups")

# 词源构词式：`ab- + norm + -al` / `half + beak` / `xantho- + -phyll`
COMPOSE_RE = re.compile(
    r"[A-Za-z\u00c0-\u024f][A-Za-z\u00c0-\u024f\-]*"
    r"(?:\s*\+\s*-?[A-Za-z\u00c0-\u024f][A-Za-z\u00c0-\u024f\-]*)+"
)


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def norm_part(s: str) -> str:
    """构词式/切分段归一：去连字符与非字母，小写。"""
    return re.sub(r"[^A-Za-z\u00c0-\u024f]", "", str(s or "")).lower()


def compose_parts(txt: str, word: str) -> list[list[str]]:
    """返回原文里所有「拼接后正好等于 word」的构词式拆法。"""
    out: list[list[str]] = []
    if not txt:
        return out
    for m in COMPOSE_RE.finditer(txt):
        parts = [norm_part(x) for x in m.group(0).split("+")]
        if not parts or any(not p for p in parts):
            continue
        if "".join(parts) == word:
            out.append(parts)
    return out


def seg_parts(pieces: list[dict]) -> list[str]:
    return [norm_part(p["surface"]) for p in pieces]


def compare(parts: list[str], pieces: list[dict]) -> str:
    """ordered = 段数/顺序/词面全同；set = 仅集合相同。"""
    segs = seg_parts(pieces)
    if parts == segs:
        return "ordered"
    if sorted(parts) == sorted(segs):
        return "set"
    return ""


def first_sentence(text: str, limit: int = 240) -> str:
    t = (text or "").strip().replace("\n", " ")
    if not t:
        return ""
    for sep in (". ", "。", "; "):
        idx = t.find(sep)
        if 0 < idx < limit:
            return t[: idx + len(sep)].strip()
    return t[:limit]


def load_master() -> set[str]:
    with open(MASTER, encoding="utf-8", errors="replace") as f:
        return {l.strip().lower() for l in f if l.strip()}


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


def build_trie(catalog: list[tuple[str, str, str]]) -> dict:
    root: dict = {}
    for form, mid, typ in catalog:
        node = root
        for ch in form:
            node = node.setdefault(ch, {})
        node.setdefault("*", []).append((form, mid, typ))
    return root


def segment_fast(word: str, trie: dict) -> list[dict]:
    """与 scripts/dp_estimate.py 同语义的快速 DP（最小未覆盖 / 最多匹配 / 片段最少）。"""
    low = word.lower()
    n = len(low)
    best: list[tuple[int, int, int, list[dict]] | None] = [None] * (n + 1)
    best[0] = (0, 0, 0, [])
    for i in range(n):
        cur = best[i]
        if cur is None:
            continue
        uncovered, neg_matched, neg_parts, pieces = cur
        cand = (uncovered + 1, neg_matched, neg_parts - 1,
                pieces + [{"surface": low[i], "id": None, "type": "link"}])
        if best[i + 1] is None or cand[:3] < best[i + 1][:3]:
            best[i + 1] = cand
        node = trie
        j = i
        while j < n:
            node = node.get(low[j])
            if node is None:
                break
            j += 1
            for form, mid, typ in node.get("*", ()):
                if typ == "prefix" and i != 0:
                    continue
                if typ == "suffix" and j != n:
                    continue
                if typ == "root" and len(form) < 3:
                    continue
                if i == 0 and j == n and form == low:
                    continue
                cand = (uncovered, neg_matched - len(form), neg_parts - 1,
                        pieces + [{"surface": word[i:j], "id": mid, "type": typ}])
                if best[j] is None or cand[:3] < best[j][:3]:
                    best[j] = cand
    if best[n] is None:
        return []
    _u, _m, _p, raw = best[n]
    merged: list[dict] = []
    for p in raw:
        if p["id"] is None and merged and merged[-1]["id"] is None:
            merged[-1]["surface"] += p["surface"]
        else:
            merged.append(p)
    if len(merged) == 1 and merged[0].get("id") and str(merged[0]["surface"]).lower() == low:
        return []
    return merged


def scan(con: sqlite3.Connection, sample_n: int, buckets: int, seed: int) -> dict:
    cat = research.load_catalog(con)
    trie = build_trie(cat)
    words_now = {str(r[0]).lower() for r in con.execute("select word from words")}
    master = load_master()
    compounds = load_compounds()
    etym = {str(r[0]).lower(): (r[1] or "") for r in con.execute(
        "select word, etymology_en from research where etymology_en is not null and etymology_en != ''")}
    has_research = {str(r[0]).lower() for r in con.execute("select word from research")}
    con_stale = con

    candidates = sorted(set(master) - words_now)
    stats: collections.Counter = collections.Counter()
    funnel = {
        "master_unique": len(set(master)),
        "words_now": len(words_now),
        "candidates": len(candidates),
    }
    reasons: collections.Counter = collections.Counter()
    tier_set: list[dict] = []
    tier_ordered: list[dict] = []
    tier_ordered_compound: list[dict] = []
    callout: dict[str, list[str]] = collections.defaultdict(list)
    no_part_rows: list[dict] = []

    t0 = time.time()
    for w in candidates:
        pieces = segment_fast(w, trie)
        if not pieces:
            stats["无切分"] += 1
            continue
        if not all(p.get("id") for p in pieces):
            stats["有残留"] += 1
            continue
        if "".join(p["surface"] for p in pieces).lower() != w:
            stats["拼接不全等"] += 1
            continue
        root_id = research.pick_root(pieces)
        if not root_id:
            stats["无root"] += 1
            continue
        txt = etym.get(w, "")
        if not txt:
            stats["无词源原文"] += 1
            continue
        matches = compose_parts(txt, w)
        if not matches:
            stats["无构词式或拼接不等"] += 1
            continue
        best_kind = ""
        best_parts: list[str] = []
        for parts in matches:
            k = compare(parts, pieces)
            if k == "ordered":
                best_kind = "ordered"
                best_parts = parts
                break
            if k == "set" and not best_kind:
                best_kind = "set"
                best_parts = parts
        if not best_kind:
            stats["构词式与切分不同"] += 1
            continue
        ok_res, why_res = research.residue_ok(pieces, w)
        if not ok_res:
            stats["残留门不过"] += 1
            callout["残留门不过：" + why_res[:12]].append(w)
            continue
        rec = {
            "word": w,
            "parts": [{"surface": p["surface"], "id": p["id"], "type": p["type"]} for p in pieces],
            "root_id": root_id,
            "etym_parts": best_parts,
            "first_sentence": first_sentence(txt),
            "n_parts": len(pieces),
            "compound": w in compounds,
            "has_research": w in has_research,
        }
        if best_kind == "set":
            stats["构词式仅集合相同（段序不符）"] += 1
            callout["段序不符"].append(w)
            continue
        tier_set.append(rec)
        if rec["compound"]:
            tier_ordered_compound.append(rec)
        else:
            tier_ordered.append(rec)
        if not rec["has_research"]:
            callout["无 research 行"].append(w)

    stats["elapsed_sec"] = 0  # 占位，稍后覆盖
    elapsed = round(time.time() - t0, 1)

    # 跨字母段抽检（8 段，每段等距取）
    def stratified(rows: list[dict], n: int, b: int) -> list[dict]:
        rows = sorted(rows, key=lambda r: r["word"])
        by_letter: dict[str, list[dict]] = collections.defaultdict(list)
        for r in rows:
            by_letter[r["word"][0]].append(r)
        letters = sorted(by_letter)
        if not letters:
            return []
        per = max(1, n // b)
        edge = [round(i * len(letters) / b) for i in range(b + 1)]
        out: list[dict] = []
        for k in range(b):
            pool = [r for L in letters[edge[k]: edge[k + 1]] for r in by_letter[L]]
            if not pool:
                continue
            take = min(per, len(pool))
            step = len(pool) / take
            for i in range(take):
                if len(out) >= n:
                    break
                out.append(pool[min(int(i * step), len(pool) - 1)])
        if len(out) < n:
            used = {r["word"] for r in out}
            for r in rows:
                if len(out) >= n:
                    break
                if r["word"] not in used:
                    out.append(r)
                    used.add(r["word"])
        return out

    return {
        "funnel": funnel,
        "stats": dict(stats),
        "elapsed_sec": elapsed,
        "catalog_forms": len(cat),
        "compounds_listed": len(compounds),
        "tier_set": tier_set,
        "tier_ordered": tier_ordered,
        "tier_ordered_compound": tier_ordered_compound,
        "reasons": dict(reasons),
        "callouts": {k: v[:20] for k, v in callout.items()},
        "sample": stratified(tier_ordered, sample_n, buckets),
        "_words_now": words_now,
    }


def plan_publish(con: sqlite3.Connection, rows: list[dict]) -> dict:
    """结构门逐条复核 + 缺部件按位置补条目。"""
    entry_of: dict[tuple[str, str], str] = {}
    used_ids = {i for (i,) in con.execute("select id from entries")}
    for eid, typ, form, extra in con.execute(
        "select id,type,form,coalesce(extra_json,'') from entries"
    ):
        bare = re.sub(r"[^A-Za-z\u00c0-\u024f]", "", str(form).strip().strip("-")).lower()
        if bare:
            entry_of.setdefault((bare, typ), eid)
        try:
            for v in json.loads(extra or "{}").get("variants", []) or []:
                vb = re.sub(r"[^A-Za-z\u00c0-\u024f]", "", str(v).strip().strip("-")).lower()
                if vb:
                    entry_of.setdefault((vb, typ), eid)
        except Exception:
            pass

    create: list[dict] = []
    pub: list[dict] = []
    blocked: collections.Counter = collections.Counter()
    blocked_part: collections.Counter = collections.Counter()
    for r in rows:
        w = r["word"]
        if "".join(norm_part(p["surface"]) for p in r["parts"]) != w:
            blocked["拼接不全等"] += 1
            continue
        if not r["parts"]:
            blocked["部件为空"] += 1
            continue
        parts = []
        missing = False
        for p in r["parts"]:
            key = (norm_part(p["surface"]), p["type"])
            eid = entry_of.get(key)
            if eid is None:
                # 规则 4：缺部件按位置补条目（df=1，provenance=etymology_expression）
                f = norm_part(p["surface"])
                if not f or not f.isalpha():
                    missing = True
                    blocked_part[p["surface"]] += 1
                    continue
                eid = f if f not in used_ids else "%s.%s" % (f, p["type"])
                used_ids.add(eid)
                entry_of[key] = eid
                create.append({"id": eid, "type": p["type"], "form": f})
            parts.append({"surface": p["surface"], "id": eid, "type": p["type"]})
        if missing:
            blocked["部件无法建档"] += 1
            continue
        if not any(p["type"] == "root" for p in parts):
            blocked["无root"] += 1
            continue
        root_id = max((p for p in parts if p["type"] == "root"), key=lambda x: len(x["surface"]))["id"]
        ok_res, why = research.residue_ok(parts, w)
        if not ok_res:
            blocked["残留门不过"] += 1
            continue
        pub.append({**r, "parts": parts, "root_id": root_id})
    return {
        "create": create,
        "pub": pub,
        "blocked": dict(blocked),
        "blocked_parts_top": blocked_part.most_common(20),
    }


def backup_db(db: str) -> str:
    os.makedirs(BACKUP_DIR, exist_ok=True)
    dst = os.path.join(BACKUP_DIR, "etymology.db.bak-" + datetime.now().strftime("%Y%m%d-%H%M%S"))
    shutil.copy2(db, dst)
    return dst


def apply(con: sqlite3.Connection, p: dict) -> dict:
    ts = now()
    for e in p["create"]:
        con.execute(
            "insert into entries(id,type,form,display,meaning_zh,meaning_en,language,etymon,"
            "uncertain,extra_json,family_count,status,updated_at) "
            "values(?,?,?,?,'','','',null,0,?,0,'published',?)",
            (e["id"], e["type"], e["form"], e["form"],
             json.dumps({"source": "etym_compose", "df": 1,
                         "provenance": "etymology_expression"}, ensure_ascii=False), ts),
        )
    added = 0
    for rec in p["pub"]:
        w = rec["word"]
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
        mj = [{"surface": x["surface"], "id": x["id"], "type": x["type"], "from": "etym_compose"}
              for x in rec["parts"]]
        if rr:
            con.execute(
                "update research set status='published', root_id=?, confidence='high', "
                "morphemes_json=?, note=?, anchor_ok=1, anchor_note=?, updated_at=? where id=?",
                (rec["root_id"], json.dumps(mj, ensure_ascii=False),
                 "evidence:etym_compose | quote: " + rec["first_sentence"][:200],
                 "构词式全等：" + " + ".join(x["surface"] for x in rec["parts"]),
                 ts, rr[0]),
            )
        con.execute(
            "insert into admin_log(action,target,detail,created_at) values(?,?,?,?)",
            ("words.publish_etym_compose", "words#%s" % wid,
             "%s | %s | evidence_kind=etym_compose | quote=%s"
             % (w, " + ".join("%s(%s)" % (x["surface"], x["type"]) for x in rec["parts"]),
                rec["first_sentence"][:160]), ts),
        )
        added += 1
    mids = {x["id"] for rec in p["pub"] for x in rec["parts"]}
    for mid in mids:
        con.execute(
            "update entries set family_count=(select count(distinct word_id) from word_parts "
            "where morpheme_id=entries.id) where id=?", (mid,)
        )
    con.commit()
    return {"entries_added": len(p["create"]), "words_added": added}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--sample", type=int, default=40)
    ap.add_argument("--buckets", type=int, default=8)
    ap.add_argument("--seed", type=int, default=20261201)
    ap.add_argument("--db", default=DB)
    ap.add_argument("--out", default=os.path.join(ROOT, "_work", "etym_compose.json"))
    args = ap.parse_args()
    if not (args.apply or args.dry_run):
        args.dry_run = True

    con = sqlite3.connect(args.db, timeout=30)
    con.row_factory = sqlite3.Row
    s = scan(con, args.sample, args.buckets, args.seed)
    p = plan_publish(con, s["tier_ordered"])
    p_compound = plan_publish(con, s["tier_ordered_compound"]) if s["tier_ordered_compound"] else {
        "create": [], "pub": [], "blocked": {}, "blocked_parts_top": []}

    report = {
        "generated_at": now(),
        "db": os.path.relpath(args.db, ROOT).replace("\\", "/"),
        "funnel": s["funnel"],
        "catalog_forms": s["catalog_forms"],
        "elapsed_sec": s["elapsed_sec"],
        "compounds_listed": s["compounds_listed"],
        "stats": s["stats"],
        "tier_set_count": len(s["tier_set"]),
        "tier_ordered_count": len(s["tier_ordered"]),
        "tier_compound_count": len(s["tier_ordered_compound"]),
        "publish_planned": len(p["pub"]),
        "publish_compound_if_allowed": len(p_compound["pub"]),
        "entries_to_create": len(p["create"]),
        "blocked": p["blocked"],
        "blocked_compound": p_compound["blocked"],
        "callouts": s["callouts"],
        "sample": s["sample"],
    }

    if args.apply:
        report["backup"] = os.path.relpath(backup_db(args.db), ROOT).replace("\\", "/")
        report.update(apply(con, p))
        report["words_after"] = con.execute("select count(*) from words").fetchone()[0]
        report["entries_after"] = con.execute("select count(*) from entries").fetchone()[0]
        report["word_parts_after"] = con.execute("select count(*) from word_parts").fetchone()[0]

    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    slim = {k: v for k, v in report.items() if k != "sample"}
    print(json.dumps(slim, ensure_ascii=False, indent=1))
    print("\n--- sample %d ---" % len(report["sample"]))
    for r in report["sample"]:
        print("%-20s %-34s etym=%s" % (
            r["word"], "|".join(x["surface"] for x in r["parts"]),
            " + ".join(r["etym_parts"])) + ("  [compound]" if r["compound"] else ""))
    con.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
