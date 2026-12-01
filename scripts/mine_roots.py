"""从 research 草稿的 etymology_en 原文里挖词根/词形候选，并按可覆盖草稿数排序。

标准依据：docs/AI-词源扩充标准.md 第 9 节——新词根/词缀只能写提案，交维护者审核；
AI 不得直接 INSERT entries，也不得把候选硬塞进单词切分。

只做三件事：
  1. 从原文里抽出「小写词形」（祖先语形式），排除已在 entries 目录（含 variants）里的形式、
     排除 master.txt 里的英语词、排除功能词；
  2. 统计该形式出现在多少条草稿的原文里（df），以及其中多少条当前没有库内词根；
  3. 按「词形是单词本身的子串（stem_match）→ 可覆盖草稿数 → df」排序，输出 JSON 报告；
     可选按第 9 节模板写 data/proposals/morphemes/root-<id>.md。

不做的事：不判断词源学对错、不写中文释义、不改 entries、不改切分。

用法：
  python scripts/mine_roots.py --top 40
  python scripts/mine_roots.py --top 20 --write-proposals
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import unicodedata
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(ROOT, "data", "db", "etymology.db")
MASTER = os.path.join(ROOT, "data", "wordlists", "master.txt")
PROPOSAL_DIR = os.path.join(ROOT, "data", "proposals", "morphemes")

# 原文里的语言阶段标签，用于给候选标 language_hint（只做提示，不做判定）
LANGS = [
    "Proto-Indo-European", "Proto-Germanic", "Proto-West Germanic", "Proto-Italic",
    "Proto-Slavic", "Proto-Celtic", "Proto-Hellenic",
    "Middle English", "Old English", "Modern English", "Early Modern English",
    "Middle French", "Old French", "Anglo-Norman", "French",
    "Middle Dutch", "Old Dutch", "Dutch", "Middle Low German", "Low German",
    "Old High German", "Middle High German", "High German", "German",
    "Medieval Latin", "Late Latin", "Vulgar Latin", "Old Latin", "Latin",
    "Ancient Greek", "Byzantine Greek", "Koine Greek", "Greek",
    "Old Norse", "Old Danish", "Old Swedish", "Danish", "Swedish", "Icelandic",
    "Italian", "Spanish", "Portuguese", "Catalan", "Romanian",
    "Old Irish", "Irish", "Welsh", "Breton", "Gaelic",
    "Arabic", "Persian", "Hebrew", "Turkish", "Sanskrit", "Hindi",
    "Afrikaans", "Malay", "Chinese", "Japanese", "Russian", "Polish", "Czech",
    "Ukrainian", "Hungarian", "Finnish", "Estonian",
]
LANG_RE = re.compile("|".join(re.escape(x) for x in sorted(LANGS, key=len, reverse=True)))

# 小写词形：允许拉丁扩展字母、连字符、星号（原始印欧语重构形式）
FORM_RE = re.compile(
    r"(?<![A-Za-z\u00c0-\u024f])\*?[a-z\u00df-\u00ff\u0101-\u017f]{3,}(?:-[a-z\u00df-\u00ff\u0101-\u017f]{3,})*(?![A-Za-z\u00c0-\u024f])"
)
# 连字符词素写法：ab- / -rog- / fer-
HYPHEN_RE = re.compile(
    r"(?<![A-Za-z\u00c0-\u024f])-?([a-z\u00df-\u00ff\u0101-\u017f]{3,})-(?![A-Za-z\u00c0-\u024f])"
)

# 原文里的功能词/虚词/编辑用语，不作为候选
STOP = {
    "the", "and", "from", "with", "see", "also", "compare", "same", "source", "doublet",
    "ultimately", "perhaps", "probably", "possibly", "likely", "which", "that", "this",
    "these", "those", "was", "were", "has", "have", "had", "been", "more", "most", "less",
    "not", "but", "its", "his", "her", "their", "are", "may", "can", "such", "then", "than",
    "when", "where", "while", "into", "via", "through", "under", "over", "after", "before",
    "between", "both", "each", "any", "all", "some", "other", "only", "very", "much", "many",
    "form", "forms", "word", "words", "term", "terms", "sense", "senses", "meaning", "origin",
    "originally", "unclear", "uncertain", "unknown", "obscure", "attested", "recorded", "found",
    "probably", "influenced", "perhaps", "alteration", "variant", "back-formation", "compound",
    "equivalent", "cognate", "ultimately", "possibly", "remodeled", "reshaped", "extended",
}


def strip_diacritics(s: str) -> str:
    n = unicodedata.normalize("NFKD", s)
    return "".join(c for c in n if not unicodedata.combining(c))


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9\-]", "", strip_diacritics(s).lower()) or "cand"


def load_master() -> set[str]:
    with open(MASTER, encoding="utf-8") as f:
        return {l.strip() for l in f if l.strip()}


def load_catalog(con) -> set[str]:
    forms: set[str] = set()
    for eid, form, extra in con.execute("select id,form,coalesce(extra_json,'') from entries"):
        forms.add(str(form).lower())
        try:
            ex = json.loads(extra or "{}")
            for v in ex.get("variants", []) or []:
                forms.add(str(v).lower())
        except Exception:
            pass
        forms.add(str(eid).lower())
    return forms


def sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+", text)
    return [p.strip() for p in parts if p.strip()]


def mine(hyphen_only: bool = False) -> list[dict]:
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    master = load_master()
    catalog = load_catalog(con)
    rows = [
        dict(r)
        for r in con.execute(
            "select word, etymology_en, source_url, source_page, updated_at, root_id"
            " from research where coalesce(etymology_en,'')<>''"
        )
    ]
    con.close()

    cand: dict[str, dict] = {}
    for r in rows:
        word = r["word"]
        text = r["etymology_en"]
        cleaned = re.sub(r"[“\"][^”\"]*[”\"]", " ", text)  # 去掉引号内释义
        found: set[str] = set()
        for m in FORM_RE.finditer(cleaned):
            form = m.group(0).strip("-").lower()
            if len(form) < 3 or form in STOP or form.isdigit():
                continue
            if form in master or form in catalog:
                continue
            found.add(form)
        # 连字符词素写法：原文写作 ab- / -rog- / fer- 的形式也算「以词素位置出现」
        hyphened: set[str] = set()
        for m in HYPHEN_RE.finditer(cleaned):
            form = m.group(1).lower()
            if len(form) < 3 or form in STOP or form.isdigit():
                continue
            if form in master or form in catalog:
                continue
            hyphened.add(form)
            found.add(form)
        if hyphen_only:
            # 只保留连字符形式的束缚词素：整词祖先从不带连字符，天然被排除
            found = set(hyphened)
        for form in found:
            c = cand.setdefault(
                form,
                {
                    "form": form, "drafts": [], "quotes": [], "urls": [],
                    "lang_hints": [], "no_root_drafts": 0, "stem_match": 0,
                },
            )
            c["drafts"].append(word)
            c["urls"].append(r["source_url"] or "")
            if form in hyphened:
                c["hyphen"] = c.get("hyphen", 0) + 1
            if not r["root_id"]:
                c["no_root_drafts"] += 1
            bare = strip_diacritics(form)
            if bare in word or (len(bare) >= 4 and bare[:4] in word):
                c["stem_match"] += 1
            idx_in_word = word.find(bare)
            short_enough = len(bare) * 2 <= len(word)
            if idx_in_word == 0 and short_enough:
                c.setdefault("roles", {})["prefix"] = c.get("roles", {}).get("prefix", 0) + 1
            elif idx_in_word > 0 and idx_in_word + len(bare) == len(word) and short_enough:
                c.setdefault("roles", {})["suffix"] = c.get("roles", {}).get("suffix", 0) + 1
            elif idx_in_word >= 0:
                c.setdefault("roles", {})["root"] = c.get("roles", {}).get("root", 0) + 1
            for s in sentences(text):
                if re.search(r"\b" + re.escape(form) + r"\b", s, re.I):
                    c["quotes"].append({"word": word, "sentence": s, "url": r["source_url"] or ""})
                    break
            idx = cleaned.lower().find(form)
            if idx > 0:
                hits = LANG_RE.findall(cleaned[max(0, idx - 60):idx])
                if hits:
                    c["lang_hints"].append(hits[-1])
            c.setdefault("retrieved_at", (r["updated_at"] or "")[:10])

    out = []
    for form, c in cand.items():
        c["df"] = len(set(c["drafts"]))
        hints: dict[str, int] = {}
        for h in c["lang_hints"]:
            hints[h] = hints.get(h, 0) + 1
        c["language_hint"] = max(hints, key=hints.get) if hints else ""
        roles = c.get("roles") or {}
        c["role"] = max(roles, key=roles.get) if roles else "root"
        c["drafts"] = sorted(set(c["drafts"]))
        out.append(c)
    out.sort(key=lambda x: (-x["stem_match"], -x["no_root_drafts"], -x["df"], x["form"]))
    return out


def cover_positional(con, form: str, role: str = "root") -> int:
    """能回填多少条草稿：前缀在词首、后缀在词尾、词根在词中。"""
    bare = strip_diacritics(form).strip("-").lower()
    if len(bare) < 3:
        return 0
    n = 0
    for (word,) in con.execute("select word from research"):
        w = strip_diacritics(word).lower()
        if role == "prefix" and w.startswith(bare) and len(bare) < len(w):
            n += 1
        elif role == "suffix" and w.endswith(bare) and len(bare) < len(w):
            n += 1
        elif role not in ("prefix", "suffix") and bare in w[1:-1]:
            n += 1
    return n


def seg_form(c: dict) -> str:
    """取原文词形里能落在英语单词上的最长前缀（如 abrogō → abrog），仅作切分建议。"""
    bare = strip_diacritics(c["form"]).lower()
    best: dict[str, int] = {}
    for w in c["drafts"]:
        for n in range(len(bare), 2, -1):
            p = bare[:n]
            if p in w:
                best[p] = best.get(p, 0) + 1
                break
    if not best:
        return bare
    return max(best, key=lambda k: (best[k], len(k)))


def proposal_md(c: dict, today: str) -> str:
    quote = c["quotes"][0] if c["quotes"] else {"word": "", "sentence": "", "url": ""}
    related = c["drafts"][:12]
    more = f"（共 {c['df']} 条草稿的原文出现该形式，其中 {c['no_root_drafts']} 条当前没有库内词根。）" if c["df"] > 1 else ""
    role = c.get("role", "root")
    sf = seg_form(c) if role == "root" else strip_diacritics(c["form"]).lower()
    seg_line = f"segment_form: {sf}\n" if role == "root" and sf != slug(c["form"]) else ""
    return f"""---
type: {role}              # root / prefix / suffix
form: {c['form']}
id: {slug(c['form'])}               # 小写，避免与现有 id 冲突
{seg_line}language: {c['language_hint'] or '待核实'}
status: pending
source_site: en.wiktionary.org
source_page: {quote['word']}
source_url: {quote['url']}
retrieved_at: {today}
df: {c['df']}
no_root_drafts: {c['no_root_drafts']}
---

## 原文摘录

> {quote['sentence']}

（逐字摘自 `{quote['url']}` 的 Etymology 章节，抓取日期 {today}；未改写、未摘要替代原文。）

## 候选性质

这是原文里出现的**词形（etymon）**，不是已确认的可切分词根。是否按 `entries.type = root` 建档、
以及它在单词里的可切分形式，由维护者判定。本提案未改动 `entries`，也未参与任何单词切分。
{('原文词形是 ' + c['form'] + '，能落在英语单词上的最长前缀是 `' + sf + '`（仅作切分建议，不是原文原形）。') if role == 'root' and sf != slug(c['form']) else ''}

## 拟议中文

原文只给出该形式的语言阶段与来源，未给中文对应。按标准第 9 节，中文释义须由维护者依原文补写，此处不代写。

## 关联单词

{chr(10).join('- ' + w for w in related)}

{more}

## 审核意见

- [ ] 原文可核对（链接可打开，句子逐字一致）
- [ ] 词形与语言阶段一致（{c['language_hint'] or '待核实'}）
- [ ] 不与现有词根重复
- [ ] 同意建档
"""


def main() -> int:
    p = argparse.ArgumentParser(description="挖词根候选并按覆盖草稿数排序")
    p.add_argument("--top", type=int, default=40)
    p.add_argument("--min-df", type=int, default=2)
    p.add_argument("--hyphen-only", action="store_true", help="只取原文连字符形式的束缚词素")
    p.add_argument("--write-proposals", action="store_true")
    p.add_argument("--proposal-top", type=int, default=200)
    p.add_argument("--only", default="", help="只写这些词形的提案（逗号分隔，调试用）")
    p.add_argument("--out", default=os.path.join(ROOT, "_work", "root_candidates.json"))
    args = p.parse_args()

    # 规则化选取（维护者 2026-12-01 授权，不再留人审）：
    #   候选须 df ≥ 2；在 etymology_en 里以连字符或独立词形出现；
    #   不等于 master.txt 里任何一个英语词（排除整词祖先）；词形长度 ≥3；
    #   --hyphen-only 时只取连字符形式的束缚词素，并要求能回填 ≥2 条草稿。
    allc = [c for c in mine(hyphen_only=args.hyphen_only) if c["df"] >= max(2, args.min_df)]
    if args.hyphen_only:
        con = sqlite3.connect(DB)
        allc = [c for c in allc if cover_positional(con, c["form"], c.get("role", "root")) >= 2]
        con.close()
    cands = allc[: args.top]
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(cands, f, ensure_ascii=False, indent=2)

    written = []
    if args.write_proposals:
        os.makedirs(PROPOSAL_DIR, exist_ok=True)
        today = datetime.now().strftime("%Y-%m-%d")
        picked = allc[: args.proposal_top]
        if args.only:
            want = {x.strip() for x in args.only.split(",") if x.strip()}
            picked = [c for c in allc if c["form"] in want]
            missing = want - {c["form"] for c in picked}
            if missing:
                print(json.dumps({"missing_forms": sorted(missing)}, ensure_ascii=False))
        for c in picked:
            path = os.path.join(PROPOSAL_DIR, f"{c.get('role', 'root')}-{slug(c['form'])}.md")
            if os.path.exists(path):
                continue
            with open(path, "w", encoding="utf-8", newline="\n") as f:
                f.write(proposal_md(c, today))
            written.append(os.path.relpath(path, ROOT).replace("\\", "/"))

    print(
        json.dumps(
            {
                "candidates_total": len(allc),
                "shown": len(cands),
                "report": os.path.relpath(args.out, ROOT).replace("\\", "/"),
                "proposals_written": len(written),
                "top": [
                    {
                        "form": c["form"], "df": c["df"], "no_root": c["no_root_drafts"],
                        "stem": c["stem_match"], "lang": c["language_hint"],
                    }
                    for c in cands[:20]
                ],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
