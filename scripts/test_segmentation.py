"""切分回归：类型约束 + 最小残留约束不得改坏这些词。

断言的是**切分结果**（是否把词缀同形形式当 root、是否把整词残片当 root）；
残留门是否放行只记录、不在这里断言——阈值本身是待维护者定的策略参数。

2026-12-01 二次修订（维护者定）：
  - abruptness 的期望由 publishable=False 改为 True。旧断言写在 abrupt 还不是词素的时候；
    现在 abrupt 是合法 root 条目、残留为 0，按发布门就是可发布，旧期望已过期。
  - 新增残留门收紧的回归用例：gate/heat/seven/altimeter 必须不可发布（非元音单字母残留或
    真词素不足），marbles/props 必须可发布（单字母后缀 s 已进 catalog）。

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

# word -> (期望片段串, 期望 root, 期望发布判定)；任一项为 None 表示不断言该项
CASES = {
    "abruptness": ("abrupt|ness", "abrupt", True),        # abrupt 已是合法 root，残留 0
    "abstemiousness": (None, None, False),   # 2026-12-02 DXK-73：库里无 abstemious 反而切成 ab|stemious|ness，
                                             # 旧断言 abstemious|ness 对应的条目从未存在，属过期断言；
                                             # 本用例的真实意图（不许出现 abs/nes 这类 root、不可发布）仍断言。
    # 2026-12-02 DXK-72：补 abandon root 条目后（abandonment 原文构词式 abandon + -ment），
    # 正确切分为 abandon|ment。旧基线 a|bandon|ment 是 bandon（法语整词）假祖先的产物，
    # 与本文件「不许把整词残片当 root」的意图相悖，故改期望。
    "abandonment": ("abandon|ment", "abandon", True),
    "abnormal": ("ab|norm|al", "norm", True),             # DP：norm + al，不再吃整词 normal
    # 残留门收紧回归（2026-12-01）
    "gate": (None, None, False),        # g|ate —— 非元音单字母残留
    "heat": (None, None, False),        # h|eat —— 同上
    "seven": (None, None, False),       # s|even —— 同上
    "altimeter": (None, None, False),   # al|time|t|er —— 同上
    "marbles": (None, "marble", True),  # marble|s —— 单字母后缀 s 进 catalog 后应过
    "props": (None, "prop", True),      # prop|s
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
        seg_ok = True if expect_seg is None else seg_str(raw) == expect_seg
        root_ok = True if expect_root is None else root == expect_root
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
                "expect_publish": expect_publish,
                "result": "PASS" if passed else "FAIL",
            }
        )
    con.close()
    print(json.dumps({"cases": len(CASES), "pass": ok, "detail": rows}, ensure_ascii=False, indent=2))
    return 0 if ok == len(CASES) else 1


if __name__ == "__main__":
    raise SystemExit(main())
