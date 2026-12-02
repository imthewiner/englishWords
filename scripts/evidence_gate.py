"""证据锚定判定（只读）：词根是否在 etymology_en 里以词素位置出现。

规则（维护者 2026-12-01 授权口径）：
  词根形式（entry.form 及其 variants）在原文里以
    - 独立词形出现（前后不是字母），或
    - 带连字符的词素写法出现（-rog- / rog- / -rog），或
    - 原文自身的连字符切分里出现（ab- + rog-）
  视为「锚定」；只按覆盖率匹配到的子串不算锚定。

用法：
  python scripts/evidence_gate.py                 # 统计全库 draft
  python scripts/evidence_gate.py --words a,b,c   # 只看指定单词
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
import unicodedata

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(ROOT, "data", "db", "etymology.db")


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"[^a-z]", "", s.lower())


def forms_of(con, entry_id: str) -> set[str]:
    row = con.execute("select form,coalesce(extra_json,'') from entries where id=?", (entry_id,)).fetchone()
    if not row:
        return set()
    out = {str(row[0]).strip("-").lower()}
    try:
        for v in json.loads(row[1] or "{}").get("variants", []) or []:
            out.add(str(v).strip("-").lower())
    except Exception:
        pass
    return {x for x in out if x}


def anchored(forms: set[str], text: str) -> bool:
    if not text:
        return False
    low = text.lower()
    for f in forms:
        bare = norm(f)
        if len(bare) < 3:
            continue
        # 独立词形：前后不是字母
        if re.search(r"(?<![a-z])" + re.escape(f) + r"(?![a-z])", low):
            return True
        # 连字符词素写法：-rog- / rog- / -rog
        if re.search(r"(?<![a-z])-?" + re.escape(bare) + r"-?(?![a-z])", low):
            return True
        # 原文切分里出现：ab- + rog-
        if re.search(r"\b" + re.escape(bare) + r"-\b", low):
            return True
    return False


def etymon_of(con, entry_id: str) -> str:
    row = con.execute("select coalesce(etymon,'') from entries where id=?", (entry_id,)).fetchone()
    return (row[0] if row else "").strip()


def fold(s: str) -> str:
    """变音符号折叠：abrogō → abrogo，portāre → portare。"""
    n = unicodedata.normalize("NFKD", s or "")
    return "".join(c for c in n if not unicodedata.combining(c)).lower()


def etymon_present(et: str, text: str) -> bool:
    """etymon 是否在原文出现（维护者 2026-12-01 精确规格）。

    允许去尾最多 2 个字母（abrogō→abrog、portāre→portar），
    但截断后的词干不得短于 5 个字母，且仍需在原文里作为子串出现。

    这条下限是必须的：放宽到 4 个字母时 `terra`→`terr` 会命中 `terrour`、
    `manus`→`manu` 会命中 `human`，同形异源全被放行。
    """
    t = fold(text)
    L = "a-z\u00c0-\u024f\u0101-\u017f"
    cands = {fold(x) for x in re.split(r"[()（）,;/]", et) if x.strip()}
    cands.add(fold(et))
    for c in cands:
        if len(c) < 3:
            continue
        # 必须落在词首（前面不是字母）：避免 manus 命中 humanus 这种词中巧合
        if re.search("(?<![" + L + "])" + re.escape(c), t):
            return True
        for drop in (1, 2):
            stem = c[:-drop]
            if len(stem) < 5:
                continue
            if re.search("(?<![" + L + "])" + re.escape(stem), t):
                return True
    return False


def anchor_for_entry(con, entry_id: str, text: str) -> tuple[bool, str]:
    """硬门判定：词根表面锚定 且（若有 etymon）etymon 也在原文出现。

    只用「表面或 etymon 之一」会让 manhunt→man(manus) 混过去：man 作为英语词出现在
    「man + hunt」里，但词根 man 的 etymon 是 manus，原文没有。所以两条都要过。
    """
    if not entry_id or not text:
        return False, "无词根或无原文"
    forms = forms_of(con, entry_id)
    if not anchored(forms, text):
        return False, "词根表面未在原文以词素位置出现"
    et = etymon_of(con, entry_id)
    if et and not etymon_present(et, text):
        return False, "词根 etymon（%s）未在原文出现" % et[:40]
    return True, "锚定"


def hyphen_morpheme_present(con, entry_id: str, text: str) -> bool:
    """证据②：词根以连字符词素形式出现在原文（ab- + norm、-rog-、fer-）。"""
    if not entry_id or not text:
        return False
    L = "a-z\u00c0-\u024f\u0101-\u017f"
    low = text.lower()
    for f in forms_of(con, entry_id):
        bare = f.strip("-").lower()
        if len(bare) < 2:
            continue
        if re.search("(?<![" + L + "])-?" + re.escape(bare) + "-(?![" + L + "])", low) or re.search(
            "(?<![" + L + "])-" + re.escape(bare) + "(?![" + L + "])", low
        ):
            return True
    return False


def evidence_kind(
    con,
    word: str,
    parts: list[dict],
    text: str,
    root_id: str,
    template_parts: list[str] | None,
    allow_etymon: bool = False,
) -> str | None:
    """证据择一（维护者 2026-12-01，A 方案）：①模板部件 ②连字符词素。

    etymon 只证明「词根在原文出现过」，证明不了「该切在这个位置」，
    因此默认不作为发布证据（allow_etymon=False），只作记录字段。
    模板与其它证据冲突时以模板为准。
    """
    if template_parts:
        want = [p.strip("-") for p in template_parts]
        got = [str(p.get("surface", "")).strip("-") for p in parts]
        if got == want:
            return "template"
        return None  # 有模板但切分不符 → 不放行（模板优先）
    if hyphen_morpheme_present(con, root_id, text):
        return "hyphen"
    if allow_etymon:
        et = etymon_of(con, root_id)
        if et and etymon_present(et, text):
            return "etymon"
    return None


def ancestor_guard(con, entry_id: str, text: str, pieces: list[dict] | None = None) -> tuple[bool, str]:
    """整词祖先守卫（维护者 2026-12-01 授权）。

    规则：词根表面若在 etymology_en 里**作为独立整词出现、且没有连字符形式**，
    判为整词祖先，不得作词根（`abandon → a + bandon`，bandon 是法语整词，不是词根）。

    DXK-77（2026-12-02）例外：条目 provenance 为 derived_base / stem_variant 时放行——
    这类词基本身是自由词（imagine/crystal/educate），作派生基底是正当用途，
    不是把整词残片当词根。`mon`/`poly`/`ner` 这类截断没有 provenance 标记，仍拦。
    """
    if not entry_id or not text:
        return False, "无词根或无原文"
    row = con.execute("select coalesce(extra_json,'') from entries where id=?", (entry_id,)).fetchone()
    try:
        prov = json.loads(row[0] or "{}").get("provenance") if row else ""
    except Exception:
        prov = ""
    if prov in ("derived_base", "stem_variant"):
        return False, "派生词基/词干变体（provenance=%s），非整词祖先" % prov
    forms = forms_of(con, entry_id)
    L = "a-z\u00c0-\u024f\u0101-\u017f"
    low = text.lower()
    for f in forms:
        bare = f.strip("-").lower()
        if len(bare) < 2:
            continue
        standalone = re.search("(?<![" + L + "])" + re.escape(bare) + "(?![" + L + "])", low) is not None
        hyphenated = re.search("(?<![" + L + "])-?" + re.escape(bare) + "-?(?![" + L + "])", low) is not None and re.search(
            "-" + re.escape(bare) + "|" + re.escape(bare) + "-", low
        ) is not None
        if standalone and not hyphenated:
            # 只有「除词根外只剩单字母连接段」时才算整词祖先：
            # `a + bandon` 里 a 是介词不是词素，bandon 是法语整词；
            # `ab- + norma` 里 ab- 是带连字符的词缀，norma 是正常词素分解。
            if pieces is not None:
                links = [p for p in pieces if not p.get("id")]
                if any(len(str(p.get("surface", ""))) > 1 for p in links):
                    continue
            return True, "词根表面 %s 以整词形式出现（无连字符），判为整词祖先" % bare
    return False, "非整词祖先"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--words", default="")
    ap.add_argument("--apply", action="store_true", help="把 anchor_ok / confidence 写回 research（硬门依据）")
    ap.add_argument("--out", default=os.path.join(ROOT, "_work", "evidence_gate.json"))
    args = ap.parse_args()

    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    only = {w.strip().lower() for w in args.words.split(",") if w.strip()}
    rows = [
        dict(r)
        for r in con.execute(
            "select id,word,root_id,coalesce(etymology_en,'') en,coalesce(confidence,'') cf,status"
            " from research where status in ('draft','published')"
        )
    ]
    if only:
        rows = [r for r in rows if r["word"].lower() in only]

    res = {"total": len(rows), "with_root": 0, "anchored": 0, "downgraded_by_coverage": 0, "details": []}
    conf_dist = {"high": 0, "medium": 0, "low": 0}
    for r in rows:
        if not r["root_id"]:
            conf_dist["low"] += 1
            if args.apply:
                con.execute(
                    "update research set anchor_ok=0, anchor_note=?, confidence='low' where id=?",
                    ("无库内词根", r["id"]),
                )
            continue
        res["with_root"] += 1
        forms = forms_of(con, r["root_id"])
        ok, why = anchor_for_entry(con, r["root_id"], r["en"])
        if ok:
            res["anchored"] += 1
            if r["cf"] != "high":
                res["downgraded_by_coverage"] += 1
                res["details"].append({"word": r["word"], "root": r["root_id"], "conf": r["cf"]})
        conf = "high" if ok else "medium"   # high = 有根且锚定；medium = 有根未锚定；low = 无根
        conf_dist[conf] += 1
        if args.apply:
            note = ("锚定：" + "/".join(sorted(forms)[:3])) if ok else why
            con.execute(
                "update research set anchor_ok=?, anchor_note=?, confidence=? where id=?",
                (1 if ok else 0, note, conf, r["id"]),
            )
    if args.apply:
        con.commit()
    res["confidence"] = conf_dist
    res["anchored_pct"] = round(100.0 * res["anchored"] / max(len(rows), 1), 1)
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(res, f, ensure_ascii=False, indent=2)
    print(
        json.dumps(
            {k: res[k] for k in ("total", "with_root", "anchored", "downgraded_by_coverage", "anchored_pct", "confidence")},
            ensure_ascii=False,
        )
    )
    con.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
