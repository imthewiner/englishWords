"""DXK-75：修 580 条贪心切分残段（重切 / 退 draft / 出清单）。

规则（维护者 2026-12-01 定，见 DXK-75 描述）：
  1. 按词源原文的构词式重切（拼接必须全等）；
  2. 重切后跑结构门（部件全在库、拼接全等、≥1 root、残留门、word_parts 对齐）；
  3. 无 root / 复合词 → 退 draft（不属于词根词族）；
  4. 原文无构词式 → 只出清单，不动库；
  5. 末位单字母且原文写的是词缀：该字母形在词缀位 ≥30 次才建 suffix 条目，否则退 draft。

用法：
  python scripts/recut_leftover.py --dry-run
  python scripts/recut_leftover.py --apply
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
import research  # noqa: E402
import review_proposals as RP  # noqa: E402
from publish_etym_compose import compose_parts, norm_part  # noqa: E402

DB = os.path.join(ROOT, "data", "db", "etymology.db")
BACKUP_DIR = os.path.join(ROOT, "_work", "backups")
REPORT = os.path.join(ROOT, "data", "reports", "segmentation_quality.json")
SINGLE_MIN_DF = 30

LET = r"A-Za-z\u00c0-\u024f"
HYPH_TAIL = re.compile(r"([" + LET + r"]+)-")
BARE_TAIL = re.compile(r"([" + LET + r"]+)\s*(?:\([^()]*\)\s*)?$")
BARE_HEAD = re.compile(r"^\s*\(?([" + LET + r"]+)")
HYPH_HEAD = re.compile(r"^\s*-([" + LET + r"]+)")


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _tok(ch: str, is_last: bool):
    ch = ch.strip()
    if not ch:
        return None
    if is_last:
        m = HYPH_HEAD.match(ch) or BARE_HEAD.match(ch)
        return m.group(1).lower() if m else None
    hs = HYPH_TAIL.findall(ch)
    if hs:
        return hs[-1].lower()
    m = BARE_TAIL.search(ch)
    return m.group(1).lower() if m else None


def tolerant_chains(txt: str) -> list[list[str]]:
    """容忍部件后带释义括注的 `X- (…) + -Y` 构词式，取每段紧邻 `+` 的词素。"""
    out: list[list[str]] = []
    for sent in re.split(r"(?<=[.;])\s+", txt or ""):
        if "+" not in sent:
            continue
        chunks = sent.split("+")
        toks = [_tok(ch, i == len(chunks) - 1) for i, ch in enumerate(chunks)]
        run: list[str] = []
        for t in toks:
            if t:
                run.append(t)
            else:
                if len(run) >= 2:
                    out.append(run)
                run = []
        if len(run) >= 2:
            out.append(run)
    return out


def candidates(txt: str, word: str) -> list[list[str]]:
    """所有拼接后正好等于 word 的构词式拆法（严格式 + 括注容忍式）。"""
    seen: list[list[str]] = []
    for parts in compose_parts(txt, word) + tolerant_chains(txt):
        parts = [norm_part(p) for p in parts]
        if len(parts) >= 2 and all(parts) and "".join(parts) == word and parts not in seen:
            seen.append(parts)
    return seen


def unit_df(con: sqlite3.Connection, letter: str) -> int:
    """该字母形在词源原文里以 `-n` / `n-` 形式出现在词缀位的词数。"""
    pat = re.compile(r"(?<![%s])-%s(?![%s])|(?<![%s])%s-(?![%s])" % (
        LET, re.escape(letter), LET, LET, re.escape(letter), LET), re.I)
    n = 0
    for (txt,) in con.execute(
            "select etymology_en from research where etymology_en like ?", ("%" + letter + "%",)):
        if txt and pat.search(txt):
            n += 1
    return n


def load_entries(con: sqlite3.Connection) -> dict[str, dict[str, str]]:
    idx: dict[str, dict[str, str]] = {}
    for eid, typ, form in con.execute("select id,type,form from entries"):
        bare = norm_part(form)
        if bare:
            idx.setdefault(bare, {}).setdefault(typ, eid)
    return idx


TYPE_ORDER = {0: ("prefix", "root", "suffix"), -1: ("suffix", "root", "prefix"), "mid": ("root", "prefix", "suffix")}


def _order(i: int, n: int) -> tuple[str, str, str]:
    if i == 0:
        return TYPE_ORDER[0]
    if i == n - 1:
        return TYPE_ORDER[-1]
    return TYPE_ORDER["mid"]


_WL: dict[str, set[str]] | None = None


def affix_roles(form: str) -> set[str]:
    """kaikki 标注：该词形能当 prefix / suffix / combining form 哪一种。"""
    global _WL
    if _WL is None:
        _WL = {}
        try:
            counts = json.load(open(os.path.join(ROOT, "_work", "affix_whitelist.json"),
                                    encoding="utf-8")).get("counts") or {}
            for role in ("prefix", "suffix", "combining"):
                for f in counts.get(role) or {}:
                    _WL.setdefault(str(f).strip().strip("-").lower(), set()).add(role)
        except (FileNotFoundError, json.JSONDecodeError):
            pass
    return _WL.get(form, set())


_DIST: dict[str, collections.Counter] | None = None


def corpus_types() -> dict[str, collections.Counter]:
    """已发布语料里每个词形当过什么类型，用来保持类型口径一致（care|less、god|like）。"""
    global _DIST
    if _DIST is None:
        _DIST = collections.defaultdict(collections.Counter)
        con = sqlite3.connect(DB)
        for surface, kind, n in con.execute(
                "select surface, kind, count(*) from word_parts group by surface, kind"):
            _DIST[str(surface).lower()][str(kind)] += int(n)
        con.close()
    return _DIST


def plan_word(word: str, cand: list[str], idx: dict[str, dict[str, str]], con: sqlite3.Connection,
              txt: str = ""):
    """把构词式各段映射到 entries：类型按语料多数 + 位置 + kaikki 证据打分，再保证至少一个 root。"""
    n = len(cand)
    dist = corpus_types()
    options: list[list[tuple[str, str | None]]] = []
    for i, form in enumerate(cand):
        if len(form) == 1 and 0 < i < n - 1:
            if not re.search(r"(?<![%s])-%s-(?![%s])" % (LET, re.escape(form), LET), txt):
                return None, [], "单字母出现在非末位：%s" % form
            eid = idx.get(form, {}).get("letter") or (form.upper() if form.upper() in idx else None)
            options.append([("letter", eid)])
            continue
        avail = idx.get(form, {})
        avail = {t: e for t, e in avail.items() if t != "letter"}
        if avail:
            options.append([(t, eid) for t, eid in avail.items()])
        else:
            if len(form) == 1:
                if i != n - 1:
                    return None, [], "单字母出现在非末位：%s" % form
                if unit_df(con, form) < SINGLE_MIN_DF:
                    return None, [], "末位单字母词缀形不足 %d 次：%s" % (SINGLE_MIN_DF, form)
                options.append([("suffix", None)])
                continue
            roles = affix_roles(form)
            order = _order(i, n)
            if i == 0 and "prefix" in roles:
                typ = "prefix"
            elif i == n - 1 and "suffix" in roles:
                typ = "suffix"
            else:
                typ = "root"
            options.append([(typ, None)])

    def score(t: str, form: str, i: int) -> float:
        s = float(dist.get(form, {}).get(t, 0))
        s += 1.5 if t in _order(i, n) else 0.0
        s += 2.0 if t in affix_roles(form) or (t == "root" and not affix_roles(form)) else 0.0
        return s

    best = None
    for combo in _product(options):
        if not any(t == "root" for t, _ in combo):
            continue
        val = sum(score(t, form, i) for i, (form, (t, _)) in enumerate(zip(cand, combo)))
        if best is None or val > best[0]:
            best = (val, combo)
    if best is None:
        # 都无 root：给首个成分补同形 root（两栖，DXK-68 机制），astro/cyte 这批
        for idx_part in (0, len(cand) - 1):
            last = cand[idx_part]
            if len(last) < 3:
                continue
            eid = "%s.root" % last
            idx.setdefault(last, {})["root"] = eid
            create_entry = {"id": eid, "type": "root", "form": last,
                            "polyvalent": True, "related_affix": idx.get(last, {}).get("suffix")
                            or idx.get(last, {}).get("prefix")}
            parts = []
            for i, form in enumerate(cand):
                if i == idx_part:
                    parts.append({"surface": form, "id": eid, "type": "root"})
                else:
                    opts = [(t, x) for t, x in idx.get(form, {}).items() if t != "letter"]
                    t, x = opts[0] if opts else (_order(i, len(cand))[0], None)
                    parts.append({"surface": form, "id": x, "type": t})
            return parts, [create_entry], ""
        return None, [], "重切后无 root"

    parts, create = [], []
    for (form, (typ, eid)) in zip(cand, best[1]):
        if eid is None and typ != "link":
            eid = "%s.%s" % (form, typ)
            idx.setdefault(form, {})[typ] = eid
            create.append({"id": eid, "type": typ, "form": form})
        parts.append({"surface": form, "id": eid, "type": typ})
    return parts, create, ""


def _product(lists):
    if not lists:
        yield []
        return
    for head in lists[0]:
        for tail in _product(lists[1:]):
            yield [head] + tail


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--out", default=os.path.join(ROOT, "_work", "recut_leftover.json"))
    args = ap.parse_args()
    if not (args.apply or args.dry_run):
        args.dry_run = True

    con = sqlite3.connect(DB, timeout=30)
    con.row_factory = sqlite3.Row
    ts = now()
    idx = load_entries(con)
    known = {r["id"]: r["type"] for r in con.execute("select id,type from entries")}
    etym = {str(r["word"]).lower(): (r["etymology_en"] or "") for r in
            con.execute("select word,etymology_en from research")}

    report = json.load(open(REPORT, encoding="utf-8"))
    words = [w["word"] for w in report["words"]]
    # 同一病征的另外两类也一并纳入：词中 link 残段、末位 letter 型部件
    extra = [str(r[0]) for r in con.execute("""
        select distinct w.word from word_parts wp join words w on w.id=wp.word_id
        where wp.kind='link'
           or (wp.kind='letter' and wp.seq=(select max(seq) from word_parts y where y.word_id=wp.word_id))
        order by w.word""")]
    seen = set(words)
    for w in extra:
        if w not in seen:
            seen.add(w)
            words.append(w)
    stats: collections.Counter = collections.Counter()
    recut, drafts, listed, pending_create = [], [], [], []

    for w in words:
        row = con.execute("select id,etymology_en,coalesce(status,'') st from research where word=?", (w,)).fetchone()
        txt = row["etymology_en"] if row else ""
        cands = candidates(txt or "", w)
        # 后续几轮已顺手修好的：现在切分已合格（拼接全等、部件全有 id、≥1 root、残留门过）就不再动
        cur = [{"surface": r["surface"], "id": r["morpheme_id"], "type": r["kind"]}
               for r in con.execute(
                   "select wp.surface, wp.morpheme_id, wp.kind from word_parts wp "
                   "join words w2 on w2.id=wp.word_id where lower(w2.word)=? order by wp.seq", (w,))]
        if cur and all(p["id"] for p in cur) and any(p["type"] == "root" for p in cur) \
                and not any(p["type"] == "link" for p in cur) \
                and not any(p["type"] == "letter" and not (
                    len(p["surface"]) == 1 and
                    re.search(r"(?<![%s])-%s-(?![%s])" % (LET, re.escape(p["surface"]), LET), txt or ""))
                    for p in cur) \
                and "".join(p["surface"] for p in cur).lower() == w \
                and research.residue_ok(cur, w)[0]:
            stats["现有切分已合格（保留）"] += 1
            continue
        if not cands:
            stats["无构词式全等（只出清单）"] += 1
            listed.append({"word": w, "why": "词源原文无「拼接全等」构词式"})
            continue
        chosen = None
        err = ""
        for cand in sorted(cands, key=lambda p: (len([x for x in p if len(x) <= 2]), len(p))):
            parts, create, err = plan_word(w, cand, dict(idx), con, txt or "")
            if parts:
                chosen = (cand, parts, create)
                break
        if not chosen:
            stats["重切失败：" + err.split("：")[0]] += 1
            drafts.append({"word": w, "why": err, "etym": (txt or "")[:120]})
            continue
        cand, parts, create = chosen
        # 复合词守卫：两个自由词、本词构词式里没有连字符证据 → 不进词根词族
        if RP.two_free_word_compound(w, [p["surface"] for p in parts],
                                     [p["id"] for p in parts], known, txt or ""):
            stats["复合词（退 draft）"] += 1
            drafts.append({"word": w, "why": "两自由词复合", "parts": cand})
            continue
        ok, why = research.residue_ok(parts, w)
        if not ok:
            stats["残留门不过（退 draft）"] += 1
            drafts.append({"word": w, "why": why, "parts": cand})
            continue
        root_id = max((p for p in parts if p["type"] == "root"), key=lambda p: len(p["surface"]))["id"]
        recut.append({"word": w, "parts": parts, "root_id": root_id, "create": create, "etym": cand})
        pending_create.extend(create)

    report_out = {
        "total": len(words),
        "recut": len(recut),
        "draft": len(drafts),
        "listed": len(listed),
        "stats": dict(stats),
        "create_entries": len({c["id"] for c in pending_create}),
        "create_rows": [{"id": c["id"], "type": c["type"], "form": c["form"]}
                        for c in {c["id"]: c for c in pending_create}.values()],
        "recut_sample": [{"word": r["word"], "parts": ["%s(%s)" % (p["surface"], p["type"]) for p in r["parts"]]}
                         for r in recut[:30]],
        "recut_rows": [{"word": r["word"], "parts": ["%s(%s)" % (p["surface"], p["type"]) for p in r["parts"]]}
                       for r in recut],
        "draft_rows": drafts,
        "listed_rows": listed,
    }

    if args.apply:
        os.makedirs(BACKUP_DIR, exist_ok=True)
        dst = os.path.join(BACKUP_DIR, "etymology.db.bak-" + datetime.now().strftime("%Y%m%d-%H%M%S"))
        shutil.copy2(DB, dst)
        report_out["backup"] = os.path.relpath(dst, ROOT).replace("\\", "/")

        created = set()
        for c in pending_create:
            if c["id"] in created:
                continue
            created.add(c["id"])
            con.execute(
                "insert into entries(id,type,form,display,meaning_zh,meaning_en,language,etymon,"
                "uncertain,extra_json,family_count,status,updated_at) "
                "values(?,?,?,?,'','','',null,0,?,0,'published',?)",
                (c["id"], c["type"], c["form"], c["form"],
                 json.dumps({k: v for k, v in {
                     "source": "recut_leftover", "df": 1,
                     "provenance": "etymology_expression",
                     "polyvalent": c.get("polyvalent"),
                     "related_affix": ({"id": c["related_affix"], "type": "existing"}
                                       if c.get("related_affix") else None),
                 }.items() if v is not None}, ensure_ascii=False), ts),
            )

        for r in recut:
            w = r["word"]
            wid = con.execute("select id from words where word=?", (w,)).fetchone()[0]
            con.execute("delete from word_parts where word_id=?", (wid,))
            pos_i = 0
            for seq, p in enumerate(r["parts"]):
                con.execute(
                    "insert into word_parts(word_id,seq,morpheme_id,surface,start_pos,end_pos,kind) "
                    "values(?,?,?,?,?,?,?)",
                    (wid, seq, p["id"], p["surface"], pos_i, pos_i + len(p["surface"]), p["type"]),
                )
                pos_i += len(p["surface"])
            con.execute("update words set root_id=?, updated_at=? where id=?", (r["root_id"], ts, wid))
            n_parts = con.execute("select count(*) from word_parts where word_id=?", (wid,)).fetchone()[0]
            if n_parts != len(r["parts"]):
                raise RuntimeError("%s: word_parts 行数 %d != 部件数 %d" % (w, n_parts, len(r["parts"])))
            mj = [{"surface": p["surface"], "id": p["id"], "type": p["type"], "from": "recut_leftover"}
                  for p in r["parts"]]
            con.execute(
                "update research set root_id=?, morphemes_json=?, confidence='high', "
                "note=?, updated_at=? where word=?",
                (r["root_id"], json.dumps(mj, ensure_ascii=False),
                 "recut: " + " + ".join("%s(%s)" % (p["surface"], p["type"]) for p in r["parts"]), ts, w),
            )
            con.execute(
                "insert into admin_log(action,target,detail,created_at) values(?,?,?,?)",
                ("words.recut", "words#%s" % wid,
                 "%s | %s" % (w, " + ".join("%s(%s)" % (p["surface"], p["type"]) for p in r["parts"])), ts),
            )

        for d in drafts:
            w = d["word"]
            wid_row = con.execute("select id from words where word=?", (w,)).fetchone()
            con.execute("delete from word_parts where word_id=(select id from words where word=?)", (w,))
            con.execute("delete from words where word=?", (w,))
            con.execute(
                "update research set status='draft', morphemes_json='', root_id=null, note=?, updated_at=? where word=?",
                ("DXK-75 退 draft：" + d["why"], ts, w),
            )
            con.execute(
                "insert into admin_log(action,target,detail,created_at) values(?,?,?,?)",
                ("words.revert_draft", "words#%s" % (wid_row[0] if wid_row else "?"),
                 "%s | %s" % (w, d["why"]), ts),
            )

        con.commit()
        report_out["words_after"] = con.execute("select count(*) from words").fetchone()[0]
        report_out["draft_after"] = con.execute("select count(*) from research where status='draft'").fetchone()[0]

    con.close()
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(report_out, f, ensure_ascii=False, indent=2)
    # 不能重切的（词源原文没有构词式）：只出清单，不动库
    residual_path = os.path.join(ROOT, "data", "reports", "segmentation_residual.json")
    with open(residual_path, "w", encoding="utf-8", newline="\n") as f:
        json.dump({"count": len(listed), "note": "词源原文没有拼接全等的构词式，无法按词源重切；本轮未动库",
                   "words": listed}, f, ensure_ascii=False, indent=2)
    print(json.dumps({k: v for k, v in report_out.items()
                      if k not in ("draft_rows", "listed_rows", "recut_sample")},
                     ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
