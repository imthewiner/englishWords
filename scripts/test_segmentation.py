"""切分回归：类型约束 + 最小残留约束不得改坏这四个词。

断言的是**切分结果**（是否把词缀同形形式当 root、是否把整词残片当 root）；
残留门是否放行只记录、不在这里断言——阈值本身是待维护者定的策略参数。

用法：python scripts/test_segmentation.py
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import research  # noqa: E402

DB = os.path.join(ROOT, "data", "db", "etymology.db")

# word -> 期望片段串（raw segment，不清空）、期望 root、期望发布判定
CASES = {
    "abruptness": ("abrupt|ness", None, False),           # ness 是 suffix，无 root → 不发布
    "abstemiousness": ("abstemious|ness", None, False),   # 不许出现 abs/nes 这类 root
    "abandonment": ("a|bandon|ment", "bandon", True),
    "abnormal": ("ab|norm|al", "norm", True),             # DP：norm + al，不再吃 norma 留 l
}


def seg_str(pieces: list[dict]) -> str:
    return "|".join(str(p.get("surface", "")) for p in pieces)


def main() -> int:
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    catalog = research.load_catalog(con)
    rows = []
    ok = 0
    for word, (expect_seg, expect_root, expect_publish) in CASES.items():
        raw, cov = research.segment(word, catalog)
        root = research.pick_root(raw)
        ok_res, why_res = research.residue_ok(raw, word)
        publishable = bool(root) and ok_res
        seg_ok = seg_str(raw) == expect_seg
        root_ok = root == expect_root
        pub_ok = True if expect_publish is None else publishable == expect_publish
        passed = seg_ok and root_ok and pub_ok
        ok += 1 if passed else 0
        rows.append(
            {
                "word": word,
                "seg": seg_str(raw),
                "expect_seg": expect_seg,
                "root": root,
                "residue_ok": ok_res,
                "residue_why": why_res,
                "publishable": publishable,
                "result": "PASS" if passed else "FAIL",
            }
        )
    con.close()
    print(json.dumps({"cases": len(CASES), "pass": ok, "detail": rows}, ensure_ascii=False, indent=2))
    return 0 if ok == len(CASES) else 1


if __name__ == "__main__":
    raise SystemExit(main())
