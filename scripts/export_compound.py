"""复合型模板词清单（DXK-67 任务 2）：只落清单，不进 words。

口径（与维护者 2026-12-01 的「全等 8,872 = 词缀型 5,932 + 复合型 3,318」同源）：
  - 取 _work/tpl_morphemes.jsonl（kaikki 模板粗提，11,604 条）；
  - 只留「部件拼接（只保留字母、小写）等于单词」的；
  - 扣掉 _work/tpl_affix.jsonl 里的词缀型；
  - 剩下的即复合型（rail+way / wood+… / fish+… 这类自由词复合）。

输出 _work/tpl_compound.jsonl：{"word":..., "parts":[...], "template":"compound"}

用法：python scripts/export_compound.py
"""
from __future__ import annotations

import json
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MORPHEMES = os.path.join(ROOT, "_work", "tpl_morphemes.jsonl")
AFFIX = os.path.join(ROOT, "_work", "tpl_affix.jsonl")
OUT = os.path.join(ROOT, "_work", "tpl_compound.jsonl")


def norm(s: str) -> str:
    return re.sub(r"[^a-z]", "", (s or "").lower())


def main() -> int:
    rows = [json.loads(l) for l in open(MORPHEMES, encoding="utf-8") if l.strip()]
    affix = {json.loads(l)["word"] for l in open(AFFIX, encoding="utf-8") if l.strip()}

    recon = [r for r in rows if norm("".join(r["parts"])) == norm(r["word"])]
    comp = [r for r in recon if r["word"] not in affix]

    with open(OUT, "w", encoding="utf-8", newline="\n") as f:
        for r in sorted(comp, key=lambda x: x["word"]):
            f.write(json.dumps(
                {"word": r["word"], "parts": r["parts"], "template": "compound"},
                ensure_ascii=False) + "\n")

    print(json.dumps({
        "tpl_morphemes": len(rows),
        "reconstruct_ok": len(recon),
        "affix": len(affix),
        "compound": len(comp),
        "out": os.path.relpath(OUT, ROOT).replace("\\", "/"),
        "sample": comp[:6],
    }, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
