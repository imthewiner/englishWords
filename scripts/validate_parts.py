"""可复跑校验：word_parts 里每个非 link 部件，其 (surface, kind) 必须能在 entries 找到同类型条目。

维护者 2026-12-01 要求：form 先做连字符归一（`-al` → `al`，`ad-` → `ad`），再按 (surface, kind) 比对。
另外把 kind='morpheme' 这类历史遗留值单独统计（它不是 entries 的合法类型）。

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
    for r in con.execute("select form, type, coalesce(extra_json,'') x from entries"):
        b = norm(r["form"])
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
        select p.surface, p.kind, count(*) n
        from word_parts p
        where p.morpheme_id is not null
        group by p.surface, p.kind
        """
    )]

    bad = []
    bad_strict = []
    legacy = []
    total = 0
    for r in rows:
        total += r["n"]
        if r["kind"] == "morpheme":
            legacy.append(r)
            continue
        if r["kind"] not in ent.get(norm(r["surface"]), set()):
            bad.append({**r, "entries_has": sorted(ent.get(norm(r["surface"]), []))})
        if r["kind"] not in strict.get(norm(r["surface"]), set()):
            bad_strict.append({**r, "entries_has": sorted(strict.get(norm(r["surface"]), []))})

    out = {
        "part_rows": total,
        "unresolved_rows": sum(b["n"] for b in bad),
        "unresolved_distinct": len(bad),
        "unresolved": sorted(bad, key=lambda x: -x["n"])[:20],
        "unresolved_rows_form_only": sum(b["n"] for b in bad_strict),
        "unresolved_distinct_form_only": len(bad_strict),
        "legacy_kind_morpheme_rows": sum(l["n"] for l in legacy),
        "legacy_kind_morpheme_distinct": len(legacy),
    }
    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=1))
    else:
        print("部件行数 %d；角色缺失（含 variants）%d 行 / %d 种；只看 form 本体 %d 行 / %d 种；历史 kind=morpheme %d 行 / %d 种"
              % (out["part_rows"], out["unresolved_rows"], out["unresolved_distinct"],
                 out["unresolved_rows_form_only"], out["unresolved_distinct_form_only"],
                 out["legacy_kind_morpheme_rows"], out["legacy_kind_morpheme_distinct"]))
        for b in out["unresolved"]:
            print("   %-14s %-8s %3d 行   entries 有 %s" % (b["surface"], b["kind"], b["n"], b["entries_has"]))
    con.close()
    return 0 if out["unresolved_rows"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
