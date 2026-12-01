"""DXK-72 G 阶段 任务1：F 之后重测「还没进 words 的词」被什么挡住（只读）。

四类口径（维护者 2026-12-01 DXK-72 描述）：
  1 有模板（_work/tpl_affix.jsonl）但缺部件：缺几个、缺哪些（top 50）
  2 有构词式（etymology_en 原文 `A + B …`）但不过结构门：细分是哪一项
  3 无构词式、DP 零残留 + 部件全在库 + ≥1 root，但仍被其它门挡：列出被哪条门挡
  4 连模板/构词式都没有（纯 DP 才可切）

门顺序与现有发布脚本一致：
  publish_templates.plan（模板路径）/ publish_etym_compose + reeval_ancestor（构词式路径）
  / evidence_gate（锚定门、整词祖先门，含 F 阶段放宽规则）。

只读：不写 words / word_parts / research。

用法：
  python scripts/blocked_after_f.py [--db data/db/etymology.db] [--out _work/blocked_after_f.json]
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import re
import sqlite3
import sys
import time
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import publish_templates as PT  # noqa: E402
import research  # noqa: E402
import dp_estimate  # noqa: E402
import gap_unlock  # noqa: E402

DB = os.path.join(ROOT, "data", "db", "etymology.db")
MASTER = os.path.join(ROOT, "data", "wordlists", "master.txt")
TPL_AFFIX = os.path.join(ROOT, "_work", "tpl_affix.jsonl")
TPL_COMPOUND = os.path.join(ROOT, "_work", "tpl_compound.jsonl")
AFFIX_INDEX = os.path.join(ROOT, "_work", "kaikki_affix_params.json")

LANG_C = "a-z\u00c0-\u024f\u0101-\u017f"


# ---------------- 载入 ----------------
def load_master() -> set[str]:
    with open(MASTER, encoding="utf-8", errors="replace") as f:
        return {l.strip().lower() for l in f if l.strip()}


def load_jsonl_parts(path: str) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    if not os.path.exists(path):
        return out
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                d = json.loads(line)
            except Exception:
                continue
            w = str(d.get("word", "")).lower()
            if w:
                out[w] = [str(x).strip().lower() for x in d.get("parts") or []]
    return out


def load_compounds() -> set[str]:
    return set(load_jsonl_parts(TPL_COMPOUND))


def load_affix_index() -> dict[str, list[dict]]:
    if not os.path.exists(AFFIX_INDEX):
        return {}
    with open(AFFIX_INDEX, encoding="utf-8") as f:
        return json.load(f)


class Entries:
    def __init__(self, con: sqlite3.Connection):
        self.entry_of: dict[tuple[str, str], str] = {}
        self.form_cands: dict[str, list[tuple[str, str]]] = {}
        self.id_forms: dict[str, set[str]] = {}
        self.id_etymon: dict[str, str] = {}
        self.types: dict[str, set[str]] = collections.defaultdict(set)
        rows = list(con.execute(
            "select id,type,form,coalesce(extra_json,''),coalesce(etymon,'') from entries "
            "order by case when type='root' then 0 else 1 end"
        ))
        for eid, typ, form, extra, ety in rows:
            forms = [str(form)]
            try:
                forms += [str(v) for v in json.loads(extra or "{}").get("variants", []) or []]
            except Exception:
                pass
            bare = []
            for f in forms:
                b = re.sub(r"[^A-Za-z\u00c0-\u024f]", "", str(f).strip().strip("-")).lower()
                if b:
                    bare.append(b)
            self.id_forms[eid] = set(bare)
            self.id_etymon[eid] = str(ety or "").strip()
            for b in bare:
                self.types[b].add(typ)
                self.entry_of.setdefault((b, typ), eid)
                self.form_cands.setdefault(b, []).append((eid, typ))

    def pick(self, form: str, pos: int, n: int) -> tuple[str | None, str]:
        cands = self.form_cands.get(form, [])
        if not cands:
            return None, "link"
        if pos == 0:
            order = ("prefix", "root", "letter", "suffix")
        elif pos == n - 1:
            order = ("suffix", "root", "letter", "prefix")
        else:
            order = ("root", "suffix", "prefix", "letter")
        for t in order:
            for cid, ct in cands:
                if ct == t:
                    return cid, ct
        return cands[0]


# ---------------- evidence_gate 的本地等价实现（批量，免逐词 SQL） ----------------
def _norm(s: str) -> str:
    import unicodedata
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"[^a-z]", "", s.lower())


def anchored(forms: set[str], text: str) -> bool:
    if not text:
        return False
    low = text.lower()
    for f in forms:
        bare = _norm(f)
        if len(bare) < 3:
            continue
        if re.search(r"(?<![a-z])" + re.escape(f) + r"(?![a-z])", low):
            return True
        if re.search(r"(?<![a-z])-?" + re.escape(bare) + r"-?(?![a-z])", low):
            return True
        if re.search(r"\b" + re.escape(bare) + r"-\b", low):
            return True
    return False


def etymon_present(et: str, text: str) -> bool:
    def fold(s: str):
        import unicodedata
        n = unicodedata.normalize("NFKD", s or "")
        return "".join(c for c in n if not unicodedata.combining(c)).lower()

    t = fold(text)
    cands = {fold(x) for x in re.split(r"[()（）,;/]", et) if x.strip()}
    cands.add(fold(et))
    for c in cands:
        if len(c) < 3:
            continue
        if re.search("(?<![" + LANG_C + "])" + re.escape(c), t):
            return True
        for drop in (1, 2):
            stem = c[:-drop]
            if len(stem) < 5:
                continue
            if re.search("(?<![" + LANG_C + "])" + re.escape(stem), t):
                return True
    return False


def anchor_check(ent: Entries, root_id: str, text: str) -> tuple[bool, str]:
    if not root_id or not text:
        return False, "无词根或无原文"
    forms = ent.id_forms.get(root_id, set())
    if not anchored(forms, text):
        return False, "词根表面未在原文以词素位置出现"
    et = ent.id_etymon.get(root_id, "")
    if et and not etymon_present(et, text):
        return False, "etymon 未在原文出现"
    return True, "锚定"


def ancestor_check(ent: Entries, root_id: str, text: str, pieces: list[dict]) -> tuple[bool, str]:
    if not root_id or not text:
        return False, "无词根或无原文"
    low = text.lower()
    for f in ent.id_forms.get(root_id, set()):
        bare = f.strip("-").lower()
        if len(bare) < 2:
            continue
        standalone = re.search("(?<![" + LANG_C + "])" + re.escape(bare) + "(?![" + LANG_C + "])", low) is not None
        hyphenated = (
            re.search("(?<![" + LANG_C + "])-?" + re.escape(bare) + "-?(?![" + LANG_C + "])", low) is not None
            and re.search("-" + re.escape(bare) + "|" + re.escape(bare) + "-", low) is not None
        )
        if standalone and not hyphenated:
            links = [p for p in pieces if not p.get("id")]
            if any(len(str(p.get("surface", ""))) > 1 for p in links):
                continue
            return True, "词根表面 %s 以整词形式出现（无连字符），判为整词祖先" % bare
    return False, "非整词祖先"


def forms_hyphen(forms: set[str], text: str) -> bool:
    low = (text or "").lower()
    for f in forms:
        bare = f.strip("-").lower()
        if len(bare) < 2:
            continue
        if re.search("(?<![" + LANG_C + "])-?" + re.escape(bare) + "-(?![" + LANG_C + "])", low):
            return True
        if re.search("(?<![" + LANG_C + "])-" + re.escape(bare) + "(?![" + LANG_C + "])", low):
            return True
    return False


# ---------------- 结构门 ----------------
def gate_split(
    ent: Entries,
    word: str,
    pieces: list[dict],
    txt: str,
    tpl_params: set[str],
    compound: bool,
    compose_evidence: bool = False,
) -> str | None:
    """返回第一条不过的门；全过返回 None。顺序与发布脚本一致。

    compose_evidence=True：切分来自 etymology_en 里「A + B + …」且拼接全等的显式构词式。
    此时锚定门与整词祖先门不再适用——构词式本身即文本证据，词根以整词形式出现在
    同一构词式里是「构件」，不是「整词祖先」（DXK-69 结论，见 memory 21015d3a）。
    """
    if not pieces:
        return "无可用切分"
    if "".join(str(p["surface"]) for p in pieces) != word:
        return "拼接不全等"
    if any(not str(p["surface"]).isalpha() for p in pieces):
        return "部件含非字母"
    if any(not p.get("id") for p in pieces):
        return "部件未建档"
    if not any(p.get("type") == "root" for p in pieces):
        return "无 root"
    for i, p in enumerate(pieces):
        if i == 0 and p.get("type") == "suffix":
            return "位置与词素类型冲突（首段是后缀）"
        if i == len(pieces) - 1 and p.get("type") == "prefix":
            return "位置与词素类型冲突（末段是前缀）"
    ok, why = research.residue_ok(pieces, word)
    if not ok:
        return "残留门：" + why
    if compose_evidence:
        # 显式构词式（拼接全等）即证据：跳过锚定与整词祖先两道散文匹配门
        return "复合型（政策：不进 words）" if compound else None
    root = research.pick_root(pieces)
    a_ok, a_why = anchor_check(ent, root, txt)
    if not a_ok:
        return "锚定门：" + a_why
    anc, anc_why = ancestor_check(ent, root, txt, pieces)
    if anc:
        forms = ent.id_forms.get(root, set())
        if forms_hyphen(forms, txt) or (forms & tpl_params):
            pass  # F 阶段放宽：连字符形式或 kaikki 模板参数 → 视为构词成分
        else:
            return "整词祖先门：" + anc_why
    if compound:
        return "复合型（政策：不进 words）"
    return None


def seg_pieces(ent: Entries, word: str, parts: list[str], mode: str = "compose") -> list[dict]:
    n = len(parts)
    out = []
    for i, p in enumerate(parts):
        if mode == "compose":
            mid, typ = ent.pick(p, i, n)
        else:  # 按位置定类型（模板路径；单字母按 PT 规则）
            typ = ("prefix" if i == 0 else "suffix" if i == n - 1 else "root")
            typ = PT.SINGLE_LETTER_AFFIX.get(p, typ)
            mid = ent.entry_of.get((p, typ))
        out.append({"surface": p, "id": mid, "type": typ})
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=DB)
    ap.add_argument("--out", default=os.path.join(ROOT, "_work", "blocked_after_f.json"))
    ap.add_argument("--top", type=int, default=50)
    args = ap.parse_args()

    t0 = time.time()
    con = sqlite3.connect(args.db, timeout=60)
    con.row_factory = sqlite3.Row
    ent = Entries(con)
    words = {str(r[0]).lower() for r in con.execute("select word from words")}
    etym = {str(r[0]).lower(): (r[1] or "") for r in con.execute(
        "select word, etymology_en from research where etymology_en is not null and etymology_en != ''")}
    catalog = research.load_catalog(con)
    con.close()
    trie = dp_estimate.build_trie(catalog)

    master = load_master()
    tpl_affix = load_jsonl_parts(TPL_AFFIX)
    compounds = load_compounds()
    affix = load_affix_index()
    P = {f for f, ts in ent.types.items() if "prefix" in ts}
    S = {f for f, ts in ent.types.items() if "suffix" in ts}
    R = {f for f, ts in ent.types.items() if "root" in ts}
    forms_all = set(ent.form_cands)

    def tpl_params_of(w: str) -> set[str]:
        out: set[str] = set()
        for row in affix.get(w, []):
            out.update(row.get("params") or [])
        return out

    candidates = sorted(master - words)
    cat: collections.Counter = collections.Counter()
    cat1 = {"total": 0, "by_missing": collections.Counter(), "missing_parts": collections.Counter(),
            "examples": collections.defaultdict(list)}
    cat2 = {"total": 0, "gates": collections.Counter(), "gate_detail": collections.Counter(),
            "by_missing": collections.Counter(), "missing_parts": collections.Counter(),
            "examples": collections.defaultdict(list)}
    cat3 = {"total": 0, "gates": collections.Counter(), "examples": collections.defaultdict(list)}
    cat4 = {"total": 0, "sub": collections.Counter(), "examples": collections.defaultdict(list)}
    template_publishable: dict[str, list[dict]] = {}
    compose_publishable: dict[str, list[dict]] = {}
    dp_only_gate_pass: dict[str, list[dict]] = {}
    missing_occ: dict[str, list[dict]] = collections.defaultdict(list)

    for w in candidates:
        txt = etym.get(w, "")
        tpl = tpl_affix.get(w)
        comp = gap_unlock.compose_parts(txt, w) if txt else None
        compound = w in compounds

        if tpl:
            cat["has_template"] += 1
            if "".join(tpl) != w:
                cat1["total"] += 1
                cat2["gates"]["拼接不全等"] += 1
                manifest = "template"
            else:
                pieces = seg_pieces(ent, w, tpl, "template")
                miss = [p for p in pieces if not p.get("id")]
                if miss:
                    cat1["total"] += 1
                    k = len(miss)
                    cat1["by_missing"]["1" if k == 1 else "2" if k == 2 else "3+"] += 1
                    for p in pieces:
                        if p.get("id"):
                            continue
                        pos = ("first" if p is pieces[0] else "last" if p is pieces[-1] else "middle")
                        cat1["missing_parts"][p["surface"]] += 1
                        missing_occ[p["surface"]].append({
                            "word": w, "pos": pos, "src": "template", "type": p["type"],
                            "hyphen": bool(forms_hyphen({p["surface"]}, txt)),
                            "tpl_param": p["surface"] in tpl_params_of(w),
                        })
                        if len(cat1["examples"][p["surface"]]) < 6:
                            cat1["examples"][p["surface"]].append(w)
                    continue
                g = gate_split(ent, w, pieces, txt, tpl_params_of(w), compound)
                if g is None:
                    template_publishable[w] = pieces
                else:
                    cat2["total"] += 1
                    cat2["gates"]["模板路径/" + g.split("：")[0]] += 1
                    cat2["gate_detail"]["模板路径/" + g] += 1
                continue

        if comp:
            cat["has_compose"] += 1
            miss = [p for p in comp if p not in forms_all]
            if miss:
                cat2["total"] += 1
                k = len(miss)
                cat2["by_missing"]["1" if k == 1 else "2" if k == 2 else "3+"] += 1
                for p in comp:
                    if p in forms_all:
                        continue
                    idx = comp.index(p)
                    pos = "first" if idx == 0 else "last" if idx == len(comp) - 1 else "middle"
                    cat2["missing_parts"][p] += 1
                    cat2["examples"]["缺部件/" + p].append(w)
                    missing_occ[p].append({
                        "word": w, "pos": pos, "src": "compose", "type": None,
                        "hyphen": bool(forms_hyphen({p}, txt)),
                        "tpl_param": p in tpl_params_of(w),
                    })
                continue
            comp_split = seg_pieces(ent, w, comp, "compose")
            dp_pieces, _cov = dp_estimate.segment_fast(w, trie)
            dp_split = ([{"surface": p["surface"], "id": p["id"], "type": p["type"]}
                         for p in dp_pieces]
                        if dp_pieces and all(p.get("id") for p in dp_pieces)
                        and len([p for p in dp_pieces if p.get("id")]) >= 2 else [])
            first_gate = None
            passed_pieces = None
            for pieces in (dp_split, comp_split):
                if not pieces:
                    continue
                g = gate_split(ent, w, pieces, txt, tpl_params_of(w), compound)
                if g is None:
                    passed_pieces = pieces
                    break
                if first_gate is None:
                    first_gate = g
            if passed_pieces is not None:
                compose_publishable[w] = passed_pieces
            else:
                cat2["total"] += 1
                key = (first_gate or "无可用切分").split("：")[0]
                cat2["gates"][key] += 1
                cat2["gate_detail"][first_gate or "无可用切分"] += 1
            continue

        # 无模板、无构词式 → 纯 DP
        cat["no_evidence"] += 1
        dp_pieces, _cov = dp_estimate.segment_fast(w, trie)
        zero = bool(dp_pieces) and all(p.get("id") for p in dp_pieces)
        root = research.pick_root(dp_pieces) if zero else None
        if zero and root:
            cat["dp_zero"] += 1
            pieces = [{"surface": p["surface"], "id": p["id"], "type": p["type"]} for p in dp_pieces]
            g = gate_split(ent, w, pieces, txt, tpl_params_of(w), compound)
            if g is None:
                dp_only_gate_pass[w] = pieces
            else:
                key = g.split("：")[0]
                cat3["total"] += 1
                cat3["gates"][key] += 1
                if len(cat3["examples"][key]) < 8:
                    cat3["examples"][key].append(w)
            continue
        cat4["total"] += 1
        if not dp_pieces:
            sub = "DP 无切分"
        elif not zero:
            sub = "DP 有残留"
        else:
            sub = "DP 零残留但无 root"
        cat4["sub"][sub] += 1
        if len(cat4["examples"][sub]) < 8:
            cat4["examples"][sub].append(w)

    # ---- 复核「全过」桶：用 evidence_gate 原函数逐条确认，避免本地批量实现口径漂移 ----
    import evidence_gate  # noqa: E402
    con2 = sqlite3.connect(args.db, timeout=60)
    con2.row_factory = sqlite3.Row
    moved = 0

    def verify(w: str, pieces: list[dict], txt: str) -> str | None:
        """返回证据门失败原因；通过返回 None（含 F 阶段祖先门放宽）。"""
        root = research.pick_root(pieces)
        a_ok, a_why = evidence_gate.anchor_for_entry(con2, root, txt)
        if not a_ok:
            return "锚定门：" + a_why
        anc, anc_why = evidence_gate.ancestor_guard(con2, root, txt, pieces)
        if anc:
            rf = ent.id_forms.get(root, set())
            if forms_hyphen(rf, txt) or (rf & tpl_params_of(w)):
                return None
            return "整词祖先门：" + anc_why
        return None

    for w in list(template_publishable):
        g = verify(w, template_publishable[w], etym.get(w, ""))
        if g:
            del template_publishable[w]
            cat2["total"] += 1
            cat2["gates"]["模板路径/" + g.split("：")[0]] += 1
            moved += 1
    for w in list(compose_publishable):
        g = verify(w, compose_publishable[w], etym.get(w, ""))
        if g:
            del compose_publishable[w]
            cat2["total"] += 1
            cat2["gates"][g.split("：")[0]] += 1
            moved += 1
    for w in list(dp_only_gate_pass):
        g = verify(w, dp_only_gate_pass[w], etym.get(w, ""))
        if g:
            del dp_only_gate_pass[w]
            cat3["total"] += 1
            cat3["gates"][g.split("：")[0]] += 1
            moved += 1
    con2.close()
    cat["verified_moved"] = moved

    # 缺失部件 top50（模板 + 构词式合并，供任务 2 用）
    def occ_summary(p: str, rows: list[dict]) -> dict:
        return {
            "part": p,
            "words": len({r["word"] for r in rows}),
            "occurrences": len(rows),
            "positions": dict(collections.Counter(r["pos"] for r in rows)),
            "types": dict(collections.Counter(r["type"] for r in rows if r["type"])),
            "src": dict(collections.Counter(r["src"] for r in rows)),
            "with_hyphen": sum(1 for r in rows if r["hyphen"]),
            "with_tpl_param": sum(1 for r in rows if r["tpl_param"]),
            "is_master_word": p in master,
            "examples": [r["word"] for r in rows[:6]],
        }

    ranked = sorted(missing_occ.items(), key=lambda kv: -len({r["word"] for r in kv[1]}))
    top50 = [occ_summary(p, rows) for p, rows in ranked[:args.top]]

    out = {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "db": os.path.relpath(args.db, ROOT).replace("\\", "/"),
        "master_total": len(master),
        "words_published": len(words),
        "candidates": len(candidates),
        "evidence_pool": {
            "has_template": cat["has_template"],
            "has_compose": cat["has_compose"],
            "no_evidence": cat["no_evidence"],
            "dp_zero_allin_root": cat["dp_zero"],
        },
        "cat1_template_missing": {
            "total": cat1["total"],
            "by_missing": dict(cat1["by_missing"]),
            "distinct_missing_parts": len(cat1["missing_parts"]),
            "top_parts": [occ_summary(p, missing_occ[p]) for p in
                          [x for x, _ in cat1["missing_parts"].most_common(20)]],
        },
        "cat2_compose_gate_blocked": {
            "total": cat2["total"],
            "by_missing": dict(cat2["by_missing"]),
            "gates": dict(cat2["gates"].most_common()),
            "gate_detail_top": dict(cat2["gate_detail"].most_common(15)),
            "distinct_missing_parts": len(cat2["missing_parts"]),
        },
        "cat3_zero_residue_other_gate": {
            "total": cat3["total"],
            "gates": dict(cat3["gates"].most_common()),
            "gate_pass_not_published": len(dp_only_gate_pass),
            "examples": dict(cat3["examples"]),
        },
        "cat4_dp_only": {
            "total": cat4["total"],
            "sub": dict(cat4["sub"].most_common()),
            "examples": dict(cat4["examples"]),
        },
        "template_publishable_unpublished": len(template_publishable),
        "compose_publishable_unpublished": len(compose_publishable),
        "compose_publishable_examples": list(compose_publishable)[:20],
        "missing_pool": {
            "distinct_parts": len(missing_occ),
            "freq_ge2_len_ge2": sum(
                1 for p, rows in missing_occ.items()
                if len({r["word"] for r in rows}) >= 2 and len(p) >= 2 and p.isalpha()
            ),
            "freq_ge2_len_ge2_with_evidence": sum(
                1 for p, rows in missing_occ.items()
                if len({r["word"] for r in rows}) >= 2 and len(p) >= 2 and p.isalpha()
                and any(r["hyphen"] or r["tpl_param"] for r in rows)
            ),
            "top50": top50,
        },
        "elapsed_sec": round(time.time() - t0, 1),
    }
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)

    slim = {k: v for k, v in out.items() if k not in ("missing_pool",)}
    print(json.dumps(slim, ensure_ascii=False, indent=1))
    print("\n缺失部件 top20（任务2 候选）：")
    for t in top50[:20]:
        print("  %-12s words=%-4d pos=%-28s hy=%-3d tpl=%-3d master=%s  %s" % (
            t["part"], t["words"], str(t["positions"]), t["with_hyphen"],
            t["with_tpl_param"], t["is_master_word"], ",".join(t["examples"][:4])))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
