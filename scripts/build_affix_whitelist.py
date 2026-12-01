"""从 kaikki（英语 Wiktionary 解析版）抽取词缀证据，落盘白名单（DXK-68）。

数据源固定：_work/kaikki-en.jsonl（3.4GB，每行一个词条）。
Wiktionary 对词缀条目有 POS 标注：prefix / suffix / infix / interfix / circumfix。
另有 combining form 一类——kaikki 这版 dump 的 pos 不单列 combining_form，
该证据落在 head_templates / senses 的 "combining form" 标注里，本脚本一并抽。

产物：_work/affix_whitelist.json，含每个词形的来源条数，可复跑。

用法
  python scripts/build_affix_whitelist.py
  python scripts/build_affix_whitelist.py --source _work/kaikki-en.jsonl --out _work/affix_whitelist.json
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import re
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

AFFIX_POS = ("prefix", "suffix", "infix", "interfix", "circumfix")
POS_RE = re.compile(rb'"pos":\s*"(' + b"|".join(p.encode() for p in AFFIX_POS) + rb')"')


def bare_form(form: str) -> str:
    """与 publish_templates.bare_form 同口径：去首尾连字符/括号注，取开头字母串。"""
    s = str(form or "").strip().lower().strip("-")
    m = re.match(r"[^\W\d_]+", s)
    return m.group(0) if m else ""


def has_combining(d: dict) -> bool:
    return "combining form" in json.dumps(d, ensure_ascii=False).lower()


def build(source: str) -> dict:
    counts: dict[str, collections.Counter] = {
        "prefix": collections.Counter(),
        "suffix": collections.Counter(),
        "infix": collections.Counter(),
        "interfix": collections.Counter(),
        "circumfix": collections.Counter(),
        "combining": collections.Counter(),
    }
    combining_pos = collections.Counter()
    raw_rows = collections.Counter()
    lines = 0
    kept = 0
    skipped_non_english = 0

    with open(source, "rb") as f:
        for line in f:
            lines += 1
            if not POS_RE.search(line):
                continue
            try:
                d = json.loads(line)
            except Exception:
                continue
            pos = d.get("pos")
            if pos not in AFFIX_POS:
                continue
            if d.get("lang") not in (None, "English"):
                skipped_non_english += 1
                continue
            kept += 1
            raw_rows[pos] += 1
            form = d.get("word") or ""
            b = bare_form(form)
            if b:
                counts[pos][b] += 1
            if has_combining(d):
                combining_pos[pos] += 1
                if b:
                    counts["combining"][b] += 1

    return {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "source": os.path.relpath(source, ROOT).replace("\\", "/"),
        "method": (
            "Wiktionary POS 标注派生的词缀证据。prefix/suffix/infix/interfix/circumfix 取 pos 字段；"
            "combining 取 head_templates/senses 里含 'combining form' 标注的词条"
            "（kaikki 这版 dump 的 pos 不单列 combining_form）。"
        ),
        "lines_scanned": lines,
        "affix_rows": kept,
        "affix_rows_by_pos": dict(raw_rows),
        "combining_rows_by_pos": dict(combining_pos),
        "skipped_non_english": skipped_non_english,
        "sizes": {k: len(v) for k, v in counts.items()},
        "counts": {k: dict(sorted(v.items())) for k, v in counts.items()},
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", default=os.path.join(ROOT, "_work", "kaikki-en.jsonl"))
    ap.add_argument("--out", default=os.path.join(ROOT, "_work", "affix_whitelist.json"))
    args = ap.parse_args()

    data = build(args.source)
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    print(json.dumps({k: data[k] for k in ("generated_at", "lines_scanned", "affix_rows",
                                          "affix_rows_by_pos", "combining_rows_by_pos", "sizes")},
                     ensure_ascii=False, indent=2))
    print("written", os.path.relpath(args.out, ROOT))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
