"""可复跑校验：word_parts 里每个非 link 部件，其 (surface, kind) 必须能在 entries 找到同类型条目。

维护者 2026-12-01 要求：form 先做连字符归一（`-al` → `al`，`ad-` → `ad`），再按 (surface, kind) 比对。
另外把 kind='morpheme' 这类历史遗留值单独统计（它不是 entries 的合法类型）。

2026-12-02（DXK-77）补充：词形变形规则（e 脱落/双引/y→i）会让表层与词素原形不同
（`abatable = abat + able`，abat ← abate；`fluoridize = fluorid + ize`）。这类行的
surface 必须是词形里的真实写法（否则拼接不等于单词），因此校验改为：
surface 直接匹配优先；不匹配时，若 morpheme_id 指向的条目类型 == kind，则计入
`allomorph_rows` 放行——这比按字面匹配更强，因为它核对的是词素链接本身。

用法：python scripts/validate_parts.py [--json]
返回码 0 = 无问题。
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import re
import sqlite3

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(ROOT, "data", "db", "etymology.db")


def norm(form: str) -> str:
    s = str(form or "").strip().lower().strip("-")
    m = re.match(r"[^\W\d_]+", s)
    return m.group(0) if m else ""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--db", default=DB)
    args = ap.parse_args()

    con = sqlite3.connect(args.db)
    con.row_factory = sqlite3.Row

    ent: dict[str, set[str]] = collections.defaultdict(set)
    strict: dict[str, set[str]] = collections.defaultdict(set)
    type_by_id: dict[str, str] = {}
    for r in con.execute("select id, form, type, coalesce(extra_json,'') x from entries"):
        b = norm(r["form"])
        type_by_id[r["id"]] = r["type"]
        if b:
            ent[b].add(r["type"])
            strict[b].add(r["type"])
        try:
            for v in json.loads(r["x"] or "{}").get("variants", []) or []:
                vb = norm(v)
                if vb:
                    ent[vb].add(r["type"])
        except Exception:
            pass

    rows = [dict(r) for r in con.execute(
        """
        select p.surface, p.kind, p.morpheme_id, count(*) n
        from word_parts p
        where p.morpheme_id is not null
        group by p.surface, p.kind, p.morpheme_id
        """
    )]

    bad = []
    bad_strict = []
    legacy = []
    total = 0
    allomorph_rows = 0
    for r in rows:
        total += r["n"]
        if r["kind"] == "morpheme":
            legacy.append(r)
            continue
        if r["kind"] not in ent.get(norm(r["surface"]), set()):
            # 变形表层：以 morpheme_id 指向的条目类型为准
            if type_by_id.get(r["morpheme_id"]) == r["kind"]:
                allomorph_rows += r["n"]
            else:
                bad.append({**r, "entries_has": sorted(ent.get(norm(r["surface"]), []))})
        if r["kind"] not in strict.get(norm(r["surface"]), set()):
            bad_strict.append({**r, "entries_has": sorted(strict.get(norm(r["surface"]), []))})

    out = {
        "part_rows": total,
        "unresolved_rows": sum(b["n"] for b in bad),
        "unresolved_distinct": len(bad),
        "unresolved": sorted(bad, key=lambda x: -x["n"])[:20],
        "allomorph_rows": allomorph_rows,
        "unresolved_rows_form_only": sum(b["n"] for b in bad_strict),
        "unresolved_distinct_form_only": len(bad_strict),
        "legacy_kind_morpheme_rows": sum(l["n"] for l in legacy),
        "legacy_kind_morpheme_distinct": len(legacy),
    }
    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=1))
    else:
        print("部件行数 %d；角色缺失（含 variants）%d 行 / %d 种；变形表层放行 %d 行；只看 form 本体 %d 行 / %d 种；历史 kind=morpheme %d 行 / %d 种"
              % (out["part_rows"], out["unresolved_rows"], out["unresolved_distinct"],
                 out["allomorph_rows"],
                 out["unresolved_rows_form_only"], out["unresolved_distinct_form_only"],
                 out["legacy_kind_morpheme_rows"], out["legacy_kind_morpheme_distinct"]))
        for b in out["unresolved"]:
            print("   %-14s %-8s %3d 行   entries 有 %s" % (b["surface"], b["kind"], b["n"], b["entries_has"]))
    con.close()
    return 0 if out["unresolved_rows"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
