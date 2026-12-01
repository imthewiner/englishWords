"""从 kaikki dump 的 etymology_templates + 53k 文本的连字符形式，挖英语词干与词缀候选。

依据（维护者 2026-12-01）：73 个词根里不少存的是拉丁引证形（norma、portare），
英语拼写里出现的是词干形（norm、port）。kaikki 的 etymology_templates 是结构化拆词
（{{prefix|en|ab|norm}}、{{suffix|en|norm|al}}），比从文本猜可靠。

规则（照旧）：
  - 只取模板里作为词素参数出现的形式（args 2..N，跳过语言码）；
  - 文本侧只取连字符形式（ab- / -al / -rog-）；
  - 排除 master.txt 里的英语整词（祖先守卫的第一道）、排除已在 entries 的形式；
  - 长度：词缀 ≥2、词根 ≥3；回填 ≥2 条草稿（位置合法）。

用法：
  python scripts/mine_kaikki.py --limit 200
  python scripts/mine_kaikki.py --limit 200 --write-proposals
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
import time
import unicodedata
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

DB = os.path.join(ROOT, "data", "db", "etymology.db")
MASTER = os.path.join(ROOT, "data", "wordlists", "master.txt")
KAIKKI = os.path.join(ROOT, "_work", "kaikki-en.jsonl")
PROPOSAL_DIR = os.path.join(ROOT, "data", "proposals", "morphemes")

WORD_RE = re.compile(r'"word":\s*"([^"]{1,40})"')
MORPH_TEMPLATES = {"prefix", "suffix", "affix", "confix", "compound", "pre", "suf"}
LANG_CODES = {"en", "eng", "english", "ine-pro", "gem-pro", "la", "grc", "ang", "enm", "fro", "frm", "dum", "non", "de", "nl", "fr", "it", "es", "ar", "sa", "he"}
HYPHEN_RE = re.compile(r"(?<![A-Za-z])-?([a-z\u00df-\u00ff\u0101-\u017f]{2,})-(?![A-Za-z])")


def norm(s: str) -> str:
    n = unicodedata.normalize("NFKD", s or "")
    return "".join(c for c in n if not unicodedata.combining(c)).lower()


def load_master() -> set[str]:
    with open(MASTER, encoding="utf-8") as f:
        return {l.strip() for l in f if l.strip()}


def load_entries() -> set[str]:
    con = sqlite3.connect(DB)
    forms = set()
    for fid, form, extra in con.execute("select id,form,coalesce(extra_json,'') from entries"):
        forms.add(norm(str(form).strip("-")))
        forms.add(norm(str(fid)))
        try:
            for v in json.loads(extra or "{}").get("variants", []) or []:
                forms.add(norm(str(v).strip("-")))
        except Exception:
            pass
    con.close()
    return forms


def scan(limit_lines: int = 0) -> tuple[dict, dict, dict]:
    """返回 (模板候选, 文本连字符候选, 统计)。"""
    master = load_master()
    tmpl: dict[str, dict] = {}
    hyph: dict[str, dict] = {}
    n = hits = 0
    t0 = time.time()
    with open(KAIKKI, encoding="utf-8") as f:
        for line in f:
            n += 1
            if limit_lines and n > limit_lines:
                break
            m = WORD_RE.search(line[:400])
            if not m:
                continue
            word = m.group(1).strip().lower()
            if word not in master:
                continue
            hits += 1
            try:
                o = json.loads(line)
            except Exception:
                continue
            for t in o.get("etymology_templates") or []:
                name = str(t.get("name", "")).lower()
                if name not in MORPH_TEMPLATES:
                    continue
                args = t.get("args") or {}
                parts = []
                for k in sorted(args, key=lambda x: (len(x), x)):
                    if not str(k).isdigit():
                        continue
                    v = str(args[k]).strip()
                    if not v or v.lower() in LANG_CODES:
                        continue
                    parts.append(v)
                for idx, p in enumerate(parts):
                    form = p.strip("-").lower()
                    if not re.fullmatch(r"[a-z][a-z'\-]{1,24}", form):
                        continue
                    role = "prefix" if idx == 0 else ("suffix" if idx == len(parts) - 1 else "root")
                    d = tmpl.setdefault(form, {"form": form, "role": {}, "words": set(), "templates": set()})
                    d["role"][role] = d["role"].get(role, 0) + 1
                    d["words"].add(word)
                    d["templates"].add(name)
            text = (o.get("etymology_text") or "").lower()
            if text:
                for hm in HYPHEN_RE.finditer(text):
                    form = hm.group(1)
                    if form in master:
                        continue
                    d = hyph.setdefault(form, {"form": form, "words": set()})
                    d["words"].add(word)
    stats = {"lines": n, "master_hits": hits, "seconds": round(time.time() - t0, 1)}
    return tmpl, hyph, stats


def cover_positional(form: str, role: str, words: list[str]) -> int:
    bare = norm(form)
    if len(bare) < 2:
        return 0
    n = 0
    for w in words:
        w = norm(w)
        if role == "prefix" and w.startswith(bare) and len(bare) < len(w):
            n += 1
        elif role == "suffix" and w.endswith(bare) and len(bare) < len(w):
            n += 1
        elif role == "root" and bare in w[1:-1]:
            n += 1
    return n


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=200, help="最多保留多少候选")
    ap.add_argument("--max-lines", type=int, default=0)
    ap.add_argument("--min-cover", type=int, default=2)
    ap.add_argument("--write-proposals", action="store_true")
    ap.add_argument("--out", default=os.path.join(ROOT, "_work", "kaikki_candidates.json"))
    args = ap.parse_args()

    tmpl, hyph, stats = scan(args.max_lines)
    master = load_master()
    known = load_entries()
    con = sqlite3.connect(DB)
    words = [r[0] for r in con.execute("select word from research")]
    con.close()

    cands = []
    for form, d in tmpl.items():
        bare = norm(form)
        if bare in known or len(bare) < 2:
            continue
        role = max(d["role"], key=d["role"].get)
        if role == "root" and len(bare) < 3:
            continue
        if role == "root" and form in master:
            continue  # 整词祖先/英语整词不作词根
        cover = cover_positional(form, role, words)
        if cover < args.min_cover:
            continue
        cands.append({"form": form, "role": role, "cover": cover, "df": len(d["words"]), "src": "template"})

    for form, d in hyph.items():
        bare = norm(form)
        if bare in known or len(bare) < 2:
            continue
        if form in master:
            continue
        role = "suffix" if any(norm(w).endswith(bare) for w in d["words"]) else (
            "prefix" if any(norm(w).startswith(bare) for w in d["words"]) else "root"
        )
        if role == "root" and len(bare) < 3:
            continue
        cover = cover_positional(form, role, words)
        if cover < args.min_cover:
            continue
        cands.append({"form": form, "role": role, "cover": cover, "df": len(d["words"]), "src": "hyphen"})

    # 去重（同形取 cover 大的），按 cover 降序
    best: dict[str, dict] = {}
    for c in cands:
        cur = best.get(c["form"])
        if cur is None or c["cover"] > cur["cover"]:
            best[c["form"]] = c
    cands = sorted(best.values(), key=lambda x: (-x["cover"], -x["df"], x["form"]))[: args.limit]

    with open(args.out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(cands, f, ensure_ascii=False, indent=2)

    written = 0
    if args.write_proposals:
        os.makedirs(PROPOSAL_DIR, exist_ok=True)
        today = datetime.now().strftime("%Y-%m-%d")
        # 为每个候选找一条真实证据：草稿原文里含该形式的句子
        con = sqlite3.connect(DB)
        con.row_factory = sqlite3.Row
        rows = [
            dict(r)
            for r in con.execute(
                "select word, coalesce(etymology_en,'') en, coalesce(source_url,'') url from research"
                " where coalesce(etymology_en,'')<>'' limit 60000"
            )
        ]
        con.close()
        for c in cands:
            bare = norm(c["form"])
            ev = None
            for r in rows:
                low = r["en"].lower()
                if bare in low:
                    for sent in re.split(r"(?<=[.!?])\s+", r["en"]):
                        if bare in sent.lower() and len(sent) >= 40:
                            ev = (r["word"], r["url"], sent.strip())
                            break
                if ev:
                    break
            if not ev:
                continue
            path = os.path.join(PROPOSAL_DIR, "%s-%s.md" % (c["role"], bare))
            if os.path.exists(path):
                continue
            with open(path, "w", encoding="utf-8", newline="\n") as f:
                f.write(
                    "---\ntype: %s\nform: %s\nid: %s\nlanguage: English\nstatus: pending\n"
                    "source_site: en.wiktionary.org\nsource_page: %s\nsource_url: %s\n"
                    "retrieved_at: %s\ncoverable_drafts: %d\n---\n\n## 原文摘录\n\n> %s\n\n"
                    "## 候选性质\n\n来自 kaikki etymology_templates 的结构化拆词参数（%s），证据句取自该词条原文。\n\n"
                    "## 拟议中文\n\n待维护者依原文补写。\n\n## 关联单词\n\n- %s\n"
                    % (
                        c["role"], c["form"], bare, ev[0], ev[1], today, c["cover"], ev[2], c["src"], ev[0]
                    )
                )
            written += 1

    print(
        json.dumps(
            {
                "scan": stats,
                "template_forms": len(tmpl),
                "hyphen_forms": len(hyph),
                "candidates_kept": len(cands),
                "proposals_written": written,
                "top": cands[:12],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
