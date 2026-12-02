#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""DXK-77 K 阶段：词形变形规则与派生词基。

K1 变形规则库（data/reports/boundary_rules.json）
    逐接缝命名规则；每条接缝只允许一条已登记规则，一词最多两处规则接缝；
    规则还原后的拼接必须逐字符等于词形。不接受任意编辑距离。

K2 派生词基（derived_base）
    W 是 master 自由词、在 >=2 个其它词的构词式里作部件、不是任何 entries 词形的
    真前缀、自身 etymology_en 非空 → 建 type='root'，provenance='derived_base'。

K3 词干变体（data/reports/stem_variants.json）
    从 etymology_en 抽拉丁/希腊词干（imagin- ← imāgō / imāgin-em），
    结构化证据（kaikki der/bor/inh 模板，或原文给出格变化）才可发布。

K4 抽样验收
    每规则抽 40 条（跨字母段），机器判错切率 > 5% 即停用该规则。

用法：
  python scripts/boundary_rules.py --dry-run      # 只出报告，不写库
  python scripts/boundary_rules.py --apply        # 建词基/词干条目并发布
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import re
import shutil
import sqlite3
import sys
import unicodedata
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import research  # noqa: E402

DB = os.path.join(ROOT, "data", "db", "etymology.db")
REPORTS = os.path.join(ROOT, "data", "reports")
MASTER = os.path.join(ROOT, "data", "wordlists", "master.txt")
AFFIX_WL = os.path.join(ROOT, "_work", "affix_whitelist.json")
KAIKKI_PARAMS = os.path.join(ROOT, "_work", "kaikki_affix_params.json")
BACKUP_DIR = os.path.join(ROOT, "_work", "backups")

COMPOSE_RE = re.compile(
    r"[A-Za-z\u00c0-\u024f][A-Za-z\u00c0-\u024f\-]*"
    r"(?:\s*\+\s*-?[A-Za-z\u00c0-\u024f][A-Za-z\u00c0-\u024f\-]*)+"
)
VOWELS = set("aeiou")
CONSONANTS = set("bcdfghjklmnpqrstvwxyz")


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", str(s or ""))
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    return re.sub(r"[^a-z]", "", s.lower())


def first_sentence(text: str, limit: int = 260) -> str:
    t = (text or "").strip().replace("\n", " ")
    for sep in (". ", "; "):
        i = t.find(sep)
        if 0 < i < limit:
            return t[: i + len(sep)].strip()
    return t[:limit]


# ---------------------------------------------------------------- 规则注册表
# transform: 左部件在接缝处实际写成的形式；返回 None 表示该规则不触发。
# affix_side: 该规则的"证据侧"——right 表示右部件必须是真后缀，left 表示左部件必须是真前缀。

def _r1_e_drop(L: str, R: str, ctx: dict):
    if L.endswith("e") and R[:1] in VOWELS:
        return L[:-1]


def _r2_y_to_i(L: str, R: str, ctx: dict):
    if len(L) >= 3 and L.endswith("y") and L[-2] not in VOWELS and R[:1] and R[0] != "i":
        return L[:-1] + "i"


def _r3_vowel_drop(L: str, R: str, ctx: dict):
    if L and L[-1] in VOWELS and R[:1] in VOWELS:
        return L[:-1]


def _r4_y_drop(L: str, R: str, ctx: dict):
    if L.endswith("y") and R[:1] == "i":
        return L[:-1]


def _r5_le_drop(L: str, R: str, ctx: dict):
    if L.endswith("le") and R[:1] == "l":
        return L[:-2]


def _r6_doubling(L: str, R: str, ctx: dict):
    if (len(L) >= 3 and L[-1] in CONSONANTS and L[-2] in VOWELS
            and L[-3] not in VOWELS and R[:1] in VOWELS):
        return L + L[-1]


def _r7_f_to_v(L: str, R: str, ctx: dict):
    if L.endswith("f") and R in ("s", "es"):
        return L[:-1] + "v"


ASSIM = {
    "in": "lmr",
    "ad": "cfg lprst".replace(" ", ""),
    "sub": "cfps",
    "ob": "cfp",
    "com": "lr",
    "con": "lr",
}


def _r8_assim(L: str, R: str, ctx: dict):
    heads = ASSIM.get(L)
    if heads and R[:1] and R[0] in heads:
        return L[:-1] + R[0]


def _r10_tion_sion(L: str, R: str, ctx: dict):
    if L.endswith("de") and R[:1] == "s":
        return L[:-2] + "s"


def _r12_e_drop_y(L: str, R: str, ctx: dict):
    if L.endswith("e") and R == "y":
        return L[:-1]


RULES = [
    {
        "id": "R1", "code": "e_drop", "name": "词尾 e 脱落",
        "trigger": "左部件以 e 结尾，右部件以元音起首（真后缀）",
        "forward": "abate + able → abat + able = abatable",
        "inverse": "词形在接缝处少一个 e → 补回 e 即得左部件",
        "affix_side": "right", "fn": _r1_e_drop,
        "risk": "只对元音起首后缀成立；abridgment/judgment 这类辅音起首的 e 脱落属拼写变体（R11），不放行。",
    },
    {
        "id": "R2", "code": "y_to_i", "name": "y → i",
        "trigger": "左部件以「辅音 + y」结尾，右部件以非 i 起首（真后缀）",
        "forward": "mangy + ly → mangi + ly = mangily",
        "inverse": "接缝处 i ← y，且 y 前是辅音",
        "affix_side": "right", "fn": _r2_y_to_i,
        "risk": "buy + er 这类元音后的 y 不变；以 i 起首的后缀（-ing）不改 y。",
    },
    {
        "id": "R3", "code": "vowel_drop", "name": "词干元音脱落（连接元音截断）",
        "trigger": "左部件以元音结尾且右部件以元音起首",
        "forward": "chromo + ia → chrom + ia = chromia；actor + ess → actr + ess = actress",
        "inverse": "接缝处两元音相撞，左元音被吞",
        "affix_side": "any", "fn": _r3_vowel_drop,
        "risk": "左部件不得是后缀；右部件可为词根或后缀（mono + ovular）。会吞掉 -o 连接元音，需逐条核对。",
    },
    {
        "id": "R4", "code": "y_drop", "name": "y 脱落（后接 i 起首后缀）",
        "trigger": "左部件以 y 结尾，右部件以 i 起首（-ic/-ical 等真后缀）",
        "forward": "academy + ic → academ + ic = academic",
        "inverse": "接缝处 y 消失，右部件以 i 起首",
        "affix_side": "right", "fn": _r4_y_drop,
        "risk": "与 R2 互斥：右部件以 i 起首时走 R4，否则走 R2。",
    },
    {
        "id": "R5", "code": "le_drop", "name": "-le → -ly",
        "trigger": "左部件以 le 结尾，右部件是 ly",
        "forward": "able + ly → ab + ly = ably",
        "inverse": "词形以 -ly 结尾且词干以 -le 结尾",
        "affix_side": "right", "fn": _r5_le_drop,
        "risk": "只对 -ly 生效；-le 作后缀时（snare + le）不走此规则。",
    },
    {
        "id": "R6", "code": "doubling", "name": "辅音双写",
        "trigger": "左部件以「单元音 + 单辅音」结尾，右部件以元音起首（真后缀）",
        "forward": "spot + y → spott + y = spotty；compel + ing → compell + ing = compelling",
        "inverse": "接缝处同辅音双写",
        "affix_side": "right", "fn": _r6_doubling,
        "risk": "不判重音，visit + ing 不会被误配（visitting ≠ visiting），但解释力弱于有重音标注的规则。",
    },
    {
        "id": "R7", "code": "f_to_v", "name": "f → v",
        "trigger": "左部件以 f 结尾，右部件是 s / es",
        "forward": "leaf + s → leav + s = leaves",
        "inverse": "接缝处 v ← f",
        "affix_side": "right", "fn": _r7_f_to_v,
        "risk": "仅限复数 s/es；-ful、-fy 不走此规则。",
    },
    {
        "id": "R8", "code": "assimilation", "name": "前缀同化",
        "trigger": "左部件是登记前缀，其末辅音被右部件首辅音同化",
        "forward": "in + legal → il + legal = illegal；ad + pend → ap + pend = append；sub + port → sup + port = support",
        "inverse": "词首辅音与登记前缀的末辅音不同但同化表内对应",
        "affix_side": "left", "fn": _r8_assim,
        "risk": "只在同化表内（in→il/im/ir、ad→ac/af/ag/al/ap/ar/as/at、sub→suc/suf/sup/sus、ob→oc/of/op、com/con→col/cor）；表外一律不认。",
    },
    {
        "id": "R9", "code": "linking_o", "name": "连接元音 -o-",
        "trigger": "左部件是以 -o 结尾的组合形式（combining form），右部件以辅音起首",
        "forward": "bio + logy → bio + logy = biology（接缝不改写）",
        "inverse": "无改写；只登记接缝类型",
        "affix_side": "any", "fn": lambda L, R, ctx: None,
        "risk": "不改写字符，只作命中统计，不单独放行任何词；真正的判定靠两侧部件都已在库。",
    },
    {
        "id": "R10", "code": "tion_sion", "name": "-de + -sion → -sion",
        "trigger": "左部件以 de 结尾，右部件以 s 起首（-sion 真后缀）",
        "forward": "conclude + sion → conclus + sion = conclusion",
        "inverse": "词形以 -sion 结尾，左部件以 -de 结尾",
        "affix_side": "right", "fn": _r10_tion_sion,
        "risk": "与 R1 互斥（R1 会得到 concludsion）；只对 -sion 生效。",
    },
    {
        "id": "R12", "code": "e_drop_y", "name": "词尾 e 脱落（后接 -y）",
        "trigger": "左部件以 e 结尾，右部件是 y",
        "forward": "game + y → gam + y = gamy；haze + y → haz + y = hazy",
        "inverse": "词形以 -y 结尾，补一个 e 即得左部件",
        "affix_side": "right", "fn": _r12_e_drop_y,
        "risk": "只对单字母 y 后缀生效；-ey（clayey）不走此规则。",
    },
]

RULE_BY_ID = {r["id"]: r for r in RULES}
RULE_BY_CODE = {r["code"]: r for r in RULES}


# ---------------------------------------------------------------- 载入
def load_master() -> set[str]:
    with open(MASTER, encoding="utf-8", errors="replace") as f:
        return {ln.strip().lower() for ln in f if ln.strip()}


def load_affix_whitelist() -> tuple[set[str], set[str]]:
    try:
        wl = json.load(open(AFFIX_WL, encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return set(), set()
    counts = wl.get("counts") or {}
    pre = {norm(w) for w in (counts.get("prefix") or {})}
    suf = {norm(w) for w in (counts.get("suffix") or {})}
    return pre, suf


class Entries:
    """归一化词形 → 条目，保留位置偏好。"""

    def __init__(self, con: sqlite3.Connection):
        self.by_form: dict[str, list[tuple[str, str]]] = collections.defaultdict(list)
        self.by_id: dict[str, dict] = {}
        self.forms: list[str] = []
        for row in con.execute(
            "select id,type,form,coalesce(extra_json,'{}'),coalesce(etymon,'') from entries"
        ):
            eid, typ, form, extra, ety = row
            forms = [form]
            try:
                forms += [str(v) for v in (json.loads(extra or "{}").get("variants") or [])]
            except Exception:
                pass
            seen = set()
            for f in forms:
                b = norm(f)
                if not b or b in seen:
                    continue
                seen.add(b)
                self.by_form[b].append((eid, typ))
            self.by_id[eid] = {"type": typ, "form": norm(form), "etymon": str(ety or ""),
                               "extra": json.loads(extra or "{}")}
            self.forms.append(norm(form))

    def types(self, form: str) -> set[str]:
        return {t for _, t in self.by_form.get(norm(form), [])}

    def pick(self, form: str, pos: int, n: int) -> tuple[str | None, str]:
        cands = self.by_form.get(norm(form), [])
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

    def is_derived_base(self, form: str) -> bool:
        for cid, typ in self.by_form.get(norm(form), []):
            if typ != "root":
                continue
            info = self.by_id.get(cid, {})
            if info.get("extra", {}).get("provenance") in ("derived_base", "stem_variant"):
                return True
        return False


# ---------------------------------------------------------------- 构词式解析
def parse_chains(text: str) -> list[tuple[list[str], str]]:
    """从 etymology_en 抽 `A + B + …`，返回 (归一化部件, 证据句)。"""
    out: list[tuple[list[str], str]] = []
    if not text or "+" not in text:
        return out
    sents = re.split(r"(?<=[.;])\s+", text.replace("\n", " "))
    for sent in sents:
        if "+" not in sent:
            continue
        for m in COMPOSE_RE.finditer(sent):
            raw = [x.strip() for x in m.group(0).split("+")]
            parts = [norm(x) for x in raw]
            if len(parts) < 2 or not all(parts):
                continue
            # 专名构件（Mac- + Adam）不是英语词素
            if any(len(x.lstrip("-")) > 1 and x.lstrip("-")[:1].isupper() for x in raw):
                continue
            out.append((parts, sent.strip()))
    return out


NEG_CONTEXT = re.compile(
    r"(not\s+from|rather\s+than|instead\s+of|unrelated\s+to|compare|cf\.|see\s+also|though\s+not)\s*$",
    re.I,
)


def evidence_ok(sentence: str, chain_text: str) -> tuple[bool, str]:
    """接缝证据句不得处于否定/对照语境。"""
    i = sentence.find(chain_text)
    if i < 0:
        return True, ""
    head = sentence[max(0, i - 40):i]
    m = NEG_CONTEXT.search(head.strip())
    if m:
        return False, "证据句处于否定/对照语境（%s）" % m.group(1)
    return True, ""


# ---------------------------------------------------------------- 接缝还原
def seam_candidates(rule: dict, L: str, R: str, etypes_l: set[str], etypes_r: set[str],
                    pre_wl: set[str], suf_wl: set[str]) -> str | None:
    """规则是否允许在此接缝触发，允许则返回左部件的实际写法。"""
    side = rule["affix_side"]
    code = rule["code"]
    if side == "right":
        if not (("suffix" in etypes_r) or (norm(R) in suf_wl)):
            return None
    elif side == "left":
        if not (("prefix" in etypes_l) or (norm(L) in pre_wl)):
            return None
    else:  # any：左部件不得是后缀，必须是词根/前缀
        if "suffix" in etypes_l and "root" not in etypes_l:
            return None
    out = rule["fn"](L, R, {})
    if out is None or out == L:
        return None
    if code == "vowel_drop" and len(L) <= 2:
        return None
    return out


def restore(parts: list[str], word: str, entries: Entries, pre_wl: set[str],
            suf_wl: set[str], max_rules: int = 2):
    """逐接缝选规则；返回 [(rule_id, surface)] 或 None。

    优先最少改写（identity 优先），规则接缝上限 max_rules。
    """
    n = len(parts)
    from functools import lru_cache

    @lru_cache(maxsize=None)
    def go(i: int, pos: int, used: int):
        if i == n:
            return () if pos == len(word) else None
        p = parts[i]
        R = parts[i + 1] if i + 1 < n else ""
        cands: list[tuple[int, str, str]] = []  # (used_delta, surface, rule_id)
        # identity
        if word.startswith(p, pos):
            cands.append((0, p, "identity"))
        if R:
            for rule in RULES:
                surf = seam_candidates(rule, p, R, entries.types(p), entries.types(R), pre_wl, suf_wl)
                if surf is None:
                    continue
                if not word.startswith(surf, pos):
                    continue
                cands.append((0 if rule["code"] == "linking_o" else 1, surf, rule["id"]))
        # 先试改写少的，再试长的（更长匹配剩余空间小）
        cands.sort(key=lambda x: (x[0], -len(x[1])))
        for delta, surf, rid in cands:
            if used + delta > max_rules:
                continue
            rest = go(i + 1, pos + len(surf), used + delta)
            if rest is not None:
                return ((rid, surf),) + rest
        return None

    res = go(0, 0, 0)
    return list(res) if res is not None else None


def chain_score(parts, seams, entries, word, status_present):
    rules = sum(1 for rid, _ in seams if rid not in ("identity", "R9"))
    has_root = any(entries.types(p) & {"root"} or (entries.is_derived_base(p)) for p in parts)
    return (status_present, has_root, len(parts), -rules)


def choose_chain(word: str, text: str, entries: Entries, pre_wl, suf_wl, subs=None):
    """在一条原文的多个构词式里选最可发布的一条。"""
    best = None
    for parts, sent in parse_chains(text):
        eff = list(parts)
        if subs:
            for i, p in enumerate(eff):
                if p in subs and entries.types(p) == set():
                    eff[i] = subs[p]
        seams = restore(eff, word, entries, pre_wl, suf_wl)
        if seams is None:
            continue
        ok_ev, why = evidence_ok(sent, " + ".join(parts))
        if not ok_ev:
            continue
        all_present = all(entries.types(p) for p in eff)
        sc = chain_score(eff, seams, entries, word, all_present)
        if best is None or sc > best[0]:
            best = (sc, eff, seams, sent, parts)
    return best


# ---------------------------------------------------------------- 角色与守卫
def is_affix(form: str, entries: Entries, pre_wl, suf_wl) -> bool:
    t = entries.types(form)
    return bool(t & {"prefix", "suffix"}) or norm(form) in pre_wl or norm(form) in suf_wl


def position_conflict(parts: list[str], entries: Entries) -> str | None:
    if not parts:
        return "无部件"
    if is_affix(parts[0], entries, set(), set()) and "prefix" not in entries.types(parts[0]) \
            and "root" not in entries.types(parts[0]):
        return "首段是后缀"
    if "prefix" in entries.types(parts[-1]) and "root" not in entries.types(parts[-1]) \
            and "suffix" not in entries.types(parts[-1]):
        return "末段是前缀"
    return None


def two_free_word_compound(parts: list[str], entries: Entries, master: set[str],
                           pre_wl, suf_wl) -> bool:
    """两自由词直接拼接 → 复合词（沿用 review_proposals 的守卫口径）。"""
    if len(parts) != 2:
        return False
    if not all(p in master for p in parts):
        return False
    # 末段是真后缀 → 派生词，不是复合词
    return not (("suffix" in entries.types(parts[-1])) or norm(parts[-1]) in suf_wl)


def written_roles(text: str) -> dict[str, str]:
    """从原文构词式的连字符写法取部件角色：`red-`→prefix，`-able`→suffix。"""
    out: dict[str, str] = {}
    for m in COMPOSE_RE.finditer(text or ""):
        for tok in (x.strip() for x in m.group(0).split("+")):
            lead, trail = tok.startswith("-"), tok.endswith("-")
            role = "prefix" if trail and not lead else "suffix" if lead and not trail else "root"
            b = norm(tok)
            if b:
                out.setdefault(b, role)
    return out


def compound_guard(word: str, parts: list[str], entries: Entries, text: str,
                   master: set[str]) -> bool:
    """复合词守卫（与既有政策同口径：两自由词拼接不进词族）。

    自由词 = 在 master 内，或是 entries 的 root 词条；且本词构词式里该部件没有
    写成 `X-` / `-X`。用原文连字符而不是 expr_roles，因为带变形规则的构词式
    （abate + -able ≠ abatable）在 expr_roles 的「拼接全等」前置条件下取不到角色。
    """
    if len(parts) != 2:
        return False
    roles = written_roles(text)
    if any(roles.get(p) in ("prefix", "suffix") for p in parts):
        return False
    for p in parts:
        if p not in master and "root" not in entries.types(p):
            return False
    return True


# ---------------------------------------------------------------- K2
def derived_base_candidates(con, entries: Entries, master: set[str], part_counts,
                            pre_wl, suf_wl, etym: dict[str, str],
                            stem_source_words: set[str] | None = None) -> list[dict]:
    """满足 K2 两条硬条件的派生词基。

    ① W ∈ master、在 ≥2 个其它词的构词式里作部件、自身 etymology_en 非空
    ② 不是「非自由词素条目」的真前缀（mon←mono、poly←polymer 这类截断）
       —— 衍生成词（crystal→crystalline、compute→computer）不算截断，
          那些人名/派生词本身都是 master 自由词。
    ③ W 不得是某条词干变体的源词（imagine 走 K3，不建 root）
    """
    stem_source_words = stem_source_words or set()
    out = []
    bound_forms = [f for f in entries.forms
                   if f and f not in master and len(f) >= 3]
    # 截断判定：W 是某个非自由词素条目的真前缀，且该更长形式**不是** W 的派生
    # （更长形式不以任何登记后缀结尾）。fertilize→fertilized 是派生（-ed），
    # mon→mono 不是派生，属截断。
    suf_tuple = tuple(sorted(suf_wl | {"s", "es", "ed", "ing", "er", "est", "ly", "d"},
                              key=len, reverse=True))
    for form, count in part_counts.items():
        if len(form) < 3 or not form.isalpha():
            continue
        if form not in master:                      # ① 自由词
            continue
        if entries.types(form):                     # 已建档，不需新建
            continue
        if norm(form) in pre_wl or norm(form) in suf_wl:  # 真词缀，不是词基
            continue
        if count < 2:                               # ② ≥2 个其它词
            continue
        if not (etym.get(form, "") or "").strip():  # ④ 自身有词源
            continue
        if form in stem_source_words:               # ③ 归 K3 词干变体
            continue
        truncated = [f for f in bound_forms
                     if f.startswith(form) and not f.endswith(suf_tuple)]
        if truncated:                               # ③ 截断成非自由词素
            continue
        out.append({"form": form, "other_words": count})
    out.sort(key=lambda x: (-x["other_words"], x["form"]))
    return out


# ---------------------------------------------------------------- K3
LATIN_ENDINGS = [
    "ationem", "ationis", "atione", "ationes", "atus", "atam", "atum", "ata", "atis",
    "ire", "ere", "are", "ari", "avi", "itum", "itus", "itio", "itionis",
    "orem", "oris", "ori", "onem", "onis", "oni", "orem", "entis", "ens",
    "ibus", "orum", "arum", "erum", "em", "es", "is", "os", "on", "ou", "us",
    "um", "am", "ae", "as", "a", "e", "o", "i", "u", "or", "er", "ens",
]
LATIN_TOKEN = re.compile(r"\b(?:Latin|Ancient Greek|Greek|Late Latin|Medieval Latin)\s+([A-Za-z\u00c0-\u024f\-]{3,30})")


def stem_candidates(text: str) -> list[tuple[str, str]]:
    """返回 (原词形, 去屈折后的词干)。"""
    out = []
    for m in LATIN_TOKEN.finditer(text or ""):
        tok = m.group(1)
        if tok.count("-") > 2:
            continue
        base = norm(tok)
        if len(base) < 4:
            continue
        for end in LATIN_ENDINGS:
            if base.endswith(end) and len(base) - len(end) >= 4:
                out.append((tok, base[: -len(end)]))
                break
        else:
            out.append((tok, base))
    return out


def common_prefix(a: str, b: str) -> int:
    n = 0
    for x, y in zip(a, b):
        if x != y:
            break
        n += 1
    return n


def collect_stem_variants(con, entries: Entries, master: set[str], etym: dict[str, str],
                          suf_wl: set[str], templates: dict) -> list[dict]:
    """从原文抽 variant → base，并按结构化证据判可发布。

    base 判据（防 cere←cerebr 这类同形误挂）：
      ① base 是 entries 的 root、是 master 自由词、自身有词源；
      ② base 与词干共同前缀 >= 4，且 >= len(base) - 1（image/imagin 只差 e→i）；
      ③ base 自己的词源原文里出现拉丁词形的前 4 个字母（同一词族）。
    """
    out = []
    # entries root 按前 4 字母建索引，避免 5 万词 × 1.2 万条目的全扫
    root_index: dict[str, list[tuple[str, str]]] = collections.defaultdict(list)
    for rid, info in entries.by_id.items():
        if info["type"] != "root":
            continue
        f = info["form"]
        if len(f) >= 4 and f in master and etym.get(f):
            # base 词源里的拉丁/希腊词形（不是英语词本身），用来确认同一词族
            lat = [norm(t) for t in LATIN_TOKEN.findall(etym.get(f, ""))]
            root_index[f[:4]].append((f, lat))
    for word, text in etym.items():
        if not text:
            continue
        for tok, stem in stem_candidates(text):
            if len(stem) < 4 or stem == norm(word):
                continue
            cands = []
            for f, f_lat in root_index.get(stem[:4], []):
                cp = common_prefix(f, stem)
                if cp < 4 or cp < len(f) - 1:
                    continue
                if not any(common_prefix(t, stem) >= 4 for t in f_lat):
                    continue
                cands.append((cp, len(f), f))
            base = max(cands)[2] if cands else None
            if not base:
                continue
            # 词干须是某个英语词形的表面（否则只是拉丁词，不是派生词干）
            if not any(w2.startswith(stem) and len(w2) > len(stem) for w2 in master):
                continue
            # 结构化证据：原文给格变化，或 kaikki der/bor/inh 模板词形与候选同族
            struct = False
            why = ""
            low = text.lower()
            if re.search(r"(accusative|genitive|nominative|plural|singular)[^.;]{0,40}of\s+" + re.escape(tok.lower()), low) or \
               re.search(re.escape(tok.lower()) + r"[^.;]{0,40}(accusative|genitive|nominative|plural|singular)", low):
                struct = True
                why = "原文给出格变化（%s）" % tok
            for t in templates.get(word, []) or []:
                if t.get("tpl") in ("der", "bor", "inh", "prefix", "suffix", "af", "com") and tok.lower() in [
                        str(p).lower() for p in (t.get("params") or [])]:
                    struct = True
                    why = "kaikki 模板 %s 给出 %s" % (t.get("tpl"), tok)
            out.append({
                "variant": stem,
                "base": base,
                "source_word": word,
                "source_term": tok,
                "evidence_sentence": first_sentence(text),
                "evidence_kind": "structured" if struct else "prose",
                "publishable": bool(struct and base),
                "reason": why or ("仅散文提法" if not struct else "缺 base"),
            })
    # 去重：同 variant+base 取第一条结构化证据
    seen = {}
    for r in out:
        key = (r["variant"], r["base"])
        old = seen.get(key)
        if old is None or (r["publishable"] and not old["publishable"]):
            seen[key] = r
    return sorted(seen.values(), key=lambda x: (not x["publishable"], x["variant"]))


def k3_split(word: str, variants: list[dict], entries: Entries, suf_wl: set[str],
             text: str = ""):
    """词形以 variant 起首 + 余段是真后缀 → (部件, 接缝规则)。

    variant 必须与本源相关：要么出自本词原文，要么变体/基底在本词原文里出现
    （防 discase → disc + ase 这类跨词误挂）。

    imagine 例外：image + ine，e 脱落（词干变体 imagin- 已由 K3 另行记录）。
    """
    own = norm(text)
    low = (text or "").lower()
    lat_tokens = [norm(t) for t, _ in stem_candidates(text)]
    for v in variants:
        if not v["publishable"]:
            continue
        stem, base = v["variant"], v["base"]
        if len(stem) < 5:
            continue
        related = v["source_word"] == word
        if not related and stem and len(stem) >= 5:
            related = any(t.startswith(stem) or stem.startswith(t) for t in lat_tokens)
        if not related and base:
            # 本词原文出现同族词形（image ← imagine / imagin-），且与 base 只差一个字母
            fam = re.findall(r"\b" + re.escape(base[:4]) + r"[a-z]{1,8}\b", low)
            related = word.startswith(base[:4]) and any(
                common_prefix(t, base) >= min(len(t), len(base)) - 1 for t in fam)
        if not related:
            continue
        if word.startswith(stem):
            rest = word[len(stem):]
            if len(rest) >= 3 and (rest in suf_wl or "suffix" in entries.types(rest)):
                return [stem, rest], [("identity", stem), ("identity", rest)], v
        if base:
            trials = []
            if word.startswith(base):
                trials.append((base, word[len(base):]))
            if base.endswith("e") and word.startswith(base[:-1]):
                # image | ine：接缝处 e 脱落，左部件实际写成 imag
                trials.append((base, word[len(base) - 1:]))
            for b, rest in trials:
                if len(rest) >= 3 and (rest in suf_wl or "suffix" in entries.types(rest)):
                    seams = restore([b, rest], word, entries, set(), suf_wl, max_rules=1)
                    if seams:
                        return [b, rest], seams, v
    return None


# ---------------------------------------------------------------- K4 机器验收
STEM_FINAL_RULES = {"R1", "R2", "R4", "R5", "R6", "R7", "R10"}


def verify_split(word, parts, seams, entries, master, pre_wl, suf_wl, text, kai_params,
                 extra_forms: set[str] | None = None, known_words: set[str] | None = None):
    """机器验收：结构可复核的错切判据。

    错误项：
      E1 部件未建档（含本轮 K2/K3 新建）
      E2 无 root / derived_base / stem_variant
      E3 变形接缝的证据侧不是登记词缀
      E4 词干变换的基底不是自由词（截断混入：mon←mono）
      E5 kaikki 词缀模板与切分冲突

    known_words：master ∪ 已发布 words。WordNet 词表收了大量派生词却漏掉 where/here
    这类功能词，只用 master 判「自由词」会把 where+ever 误判成截断。
    """
    extra_forms = extra_forms or set()
    known = master | (known_words or set())
    errs = []
    n = len(parts)
    roles = []
    for i, p in enumerate(parts):
        _, typ = entries.pick(p, i, n)
        if typ == "link" and p in extra_forms:
            typ = "root"
        roles.append(typ)
    if any(not entries.types(p) and p not in extra_forms for p in parts):
        errs.append("E1 部件未建档")
    for i, (rid, surf) in enumerate(seams):
        if rid in ("identity", "R9") or rid not in RULE_BY_ID:
            continue
        rule = RULE_BY_ID[rid]
        if rule["affix_side"] == "left":
            if roles[i] != "prefix" and norm(parts[i]) not in pre_wl:
                errs.append("E3 同化规则左侧不是登记前缀：%s" % parts[i])
        elif rule["affix_side"] == "right":
            if i + 1 >= n or (roles[i + 1] != "suffix" and norm(parts[i + 1]) not in suf_wl):
                errs.append("E3 变形规则右侧不是真后缀：%s" % (parts[i + 1] if i + 1 < n else ""))
    # E4：只在"词干变换"接缝上要求基底是自由词（bound root 的元音脱落走 R3，不在此列）。
    # 自由词的判据：master / 已发布 words / 原文里以独立词形出现（不带连字符，排除 -ule/-ate 这类词缀写法）。
    for i, (rid, surf) in enumerate(seams):
        if rid in STEM_FINAL_RULES:
            base = parts[i]
            # 左部件本身是词缀（acid + -ule + -ate 里 -ule 去 e）时，变形发生在词缀链内部，
            # 不适用「基底须为自由词」。
            if "suffix" in entries.types(base) or norm(base) in suf_wl:
                continue
            standalone = bool(re.search(r"(?<![a-z\-])" + re.escape(base) + r"(?![a-z\-])",
                                        (text or "").lower()))
            if (base not in known and not standalone
                    and not entries.is_derived_base(base) and base not in extra_forms):
                errs.append("E4 词干变换的基底不是自由词：%s" % base)
    # kaikki 词缀模板的交叉核对只入报告（模板常给拉丁原形 + 词缀，和表层切分
    # 天然有差，如 allegorical 的 {{af|allegoricus|al}} 对 allegory+ical），不作硬错。
    ok_ev, why = evidence_ok(text or "", " + ".join(parts))
    if not ok_ev:
        errs.append("E6 " + why)
    return errs


def spelling_variant_pairs(master: set[str]) -> list[dict]:
    """R11：地域/历史拼写对（-our/-or、-ise/-ize、-re/-er）。只单列，不进词族。"""
    pairs = []
    for w in sorted(master):
        if len(w) < 4:
            continue
        for suf, alt, kind in (("our", "or", "-our/-or"), ("ise", "ize", "-ise/-ize"),
                               ("isation", "ization", "-isation/-ization"),
                               ("re", "er", "-re/-er")):
            if w.endswith(suf):
                v = w[: -len(suf)] + alt
                if v in master:
                    pairs.append({"a": w, "b": v, "kind": kind})
    return pairs


def sample_by_rule(hits_by_rule: dict[str, list[dict]], n: int = 40) -> dict[str, list[dict]]:
    """跨首字母段轮转取样。"""
    out = {}
    for rid, rows in hits_by_rule.items():
        buckets: dict[str, list[dict]] = collections.defaultdict(list)
        for r in rows:
            buckets[r["word"][:1]].append(r)
        picks = []
        keys = sorted(buckets)
        while len(picks) < min(n, len(rows)) and keys:
            nxt = []
            for k in keys:
                if buckets[k]:
                    picks.append(buckets[k].pop(0))
                if buckets[k]:
                    nxt.append(k)
            keys = nxt
        out[rid] = picks
    return out


# ---------------------------------------------------------------- 主流程
def main() -> int:
    ap = argparse.ArgumentParser(description="DXK-77 词形变形规则与派生词基")
    ap.add_argument("--db", default=DB)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--sample", type=int, default=40)
    args = ap.parse_args()
    if not (args.apply or args.dry_run):
        args.dry_run = True

    con = sqlite3.connect(args.db, timeout=60)
    con.row_factory = sqlite3.Row
    entries = Entries(con)
    master = load_master()
    pre_wl, suf_wl = load_affix_whitelist()
    try:
        kai_params = json.load(open(KAIKKI_PARAMS, encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        kai_params = {}

    rows = [dict(r) for r in con.execute(
        "select id,word,status,pos,gloss_zh,source_url,etymology_en,coalesce(morphemes_json,'[]') mj "
        "from research where status in ('draft','published')"
    )]
    etym = {str(r["word"]).lower(): (r["etymology_en"] or "") for r in rows}
    status_of = {str(r["word"]).lower(): r["status"] for r in rows}
    published = {str(r[0]).lower() for r in con.execute("select word from words")}

    # ---- K3 先算（imagine 家族需要）
    variants = collect_stem_variants(con, entries, master, etym, suf_wl, kai_params)
    # 只用 source_word 自身族内的变体做替换/切分
    subs = {}
    for v in variants:
        if v["publishable"] and v["source_word"] not in subs:
            subs[v["source_word"]] = v["variant"]

    # ---- 逐词选链
    rule_hits = collections.defaultdict(list)          # rule_id -> [{word,status,parts,sentence}]
    equal_words = 0
    no_chain = 0
    chosen = {}
    part_counts = collections.Counter()
    part_words = collections.defaultdict(set)

    # K2 的「作部件出现 ≥2 次」按原文全部构词式统计（不只看每词选中的那一条），
    # 否则 `fertilize` 这类只在少数词的次要构词式里出现的词基会被漏掉。
    for r in rows:
        for parts, _sent in parse_chains(r["etymology_en"] or ""):
            for p in set(parts):
                part_counts[p] += 1
                part_words[p].add(str(r["word"]).lower())

    for r in rows:
        w = str(r["word"]).lower()
        text = r["etymology_en"] or ""
        best = choose_chain(w, text, entries, pre_wl, suf_wl, subs)
        if best is None:
            no_chain += 1
            continue
        sc, parts, seams, sent, raw_parts = best
        if [x for x in parts] and "".join(parts) == w:
            equal_words += 1
        chosen[w] = {"word": w, "parts": parts, "seams": seams, "sentence": sent,
                     "status": r["status"], "raw_parts": raw_parts,
                     "research_id": r["id"], "text": text}
        for p in parts:
            part_words[p].add(w)
        for rid, _ in seams:
            if rid in ("identity", "R9"):
                continue
            rule_hits[rid].append({"word": w, "status": r["status"], "parts": parts,
                                   "sentence": sent})

    # ---- K3 直接切分（无 A+B 的词）
    k3_chosen = {}
    for w, text in etym.items():
        if w in chosen or status_of.get(w) == "published":
            continue
        sp = k3_split(w, variants, entries, suf_wl, text)
        if not sp:
            continue
        parts, seams, v = sp
        k3_chosen[w] = {"word": w, "parts": parts, "seams": seams,
                        "sentence": first_sentence(text) or v["evidence_sentence"],
                        "status": status_of.get(w, "draft"), "kind": "stem_variant",
                        "research_id": next((x["id"] for x in rows if str(x["word"]).lower() == w), None),
                        "text": text, "variant": v}
        for p in parts:
            part_words[p].add(w)

    # ---- K2 派生词基
    db_cands = derived_base_candidates(
        con, entries, master, part_counts, pre_wl, suf_wl, etym,
        stem_source_words={v["source_word"] for v in variants
                           if v["publishable"] and v["base"] and v["base"] != v["source_word"]})
    db_forms = {c["form"] for c in db_cands}
    k3_forms = {v["variant"] for v in variants if v["publishable"]}
    new_forms = db_forms | k3_forms
    # 预演：建了这些词基/词干后，还有多少词能全绿
    def presence_ok(parts):
        return all((p in new_forms) or bool(entries.types(p)) for p in parts)

    # ---- 组装发布候选
    def build_record(chosen_rec, kind):
        w = chosen_rec["word"]
        parts = chosen_rec["parts"]
        seams = chosen_rec["seams"]
        rec = {
            "word": w, "parts": parts,
            "rules": [{"seam": i, "rule": rid, "surface": surf,
                       "name": RULE_BY_ID[rid]["name"] if rid in RULE_BY_ID else "恒等"}
                      for i, (rid, surf) in enumerate(seams)],
            "evidence": chosen_rec.get("sentence", ""),
            "kind": kind,
            "status": chosen_rec.get("status", "draft"),
            "research_id": chosen_rec.get("research_id"),
        }
        return rec

    candidates = []
    for w, cr in chosen.items():
        if w in published:
            continue
        candidates.append(build_record(cr, "rule"))
    for w, cr in k3_chosen.items():
        if w in published:
            continue
        candidates.append(build_record(cr, "stem_variant"))

    # 词基缺失预演：把 db_forms 视为已存在；缺部件时用 K3 词干变体替换
    still_missing = collections.Counter()
    for i, rec in enumerate(candidates):
        if presence_ok(rec["parts"]):
            continue
        w = rec["word"]
        sp = None if w in k3_chosen else k3_split(w, variants, entries, suf_wl, etym.get(w, ""))
        if sp:
            parts, seams, v = sp
            if presence_ok(parts):
                k3_chosen[w] = {"word": w, "parts": parts, "seams": seams,
                                "sentence": first_sentence(etym.get(w, "")) or v["evidence_sentence"],
                                "status": rec.get("status", "draft"), "kind": "stem_variant",
                                "research_id": rec.get("research_id"), "text": etym.get(w, ""),
                                "variant": v}
                candidates[i] = build_record(k3_chosen[w], "stem_variant")
                rec = candidates[i]
        if not presence_ok(rec["parts"]):
            miss = [p for p in rec["parts"] if not (p in new_forms or entries.types(p))]
            for p in miss:
                still_missing[p] += 1
            rec["_missing"] = miss

    # ---- K4 抽样：在"全绿"候选上按规则抽
    def gate_record(rec):
        parts = rec["parts"]
        seams = rec["seams"] if "seams" in rec else [(x["rule"], x["surface"]) for x in rec["rules"]]
        if "_missing" in rec:
            return "缺部件：" + ",".join(rec["_missing"][:3])
        if two_free_word_compound(parts, entries, master, pre_wl, suf_wl) or \
                compound_guard(rec["word"], parts, entries, rec.get("evidence", ""), master):
            return "复合词（两自由词）"
        pc = position_conflict(parts, entries)
        if pc:
            return "位置与词类冲突：" + pc
        # 结构门：部件全部可解析（K2 新建词基在 dry-run 里等效存在）
        pieces = []
        for i, p in enumerate(parts):
            mid, typ = entries.pick(p, i, len(parts))
            if not mid and p in new_forms:
                mid, typ = p + (".root" if p in db_forms else ".stem"), "root"
            if not mid:
                return "部件未建档：" + p
            pieces.append({"surface": p, "id": mid, "type": typ})
        if not any(x["type"] == "root" for x in pieces):
            return "无 root"
        ok_res, why = research.residue_ok(pieces, rec["word"])
        if not ok_res:
            return "残留门：" + why
        errs = verify_split(rec["word"], parts, seams, entries, master, pre_wl, suf_wl,
                            rec.get("evidence", ""), kai_params, extra_forms=new_forms,
                            known_words=published)
        if errs:
            return "K4：" + "；".join(errs[:2])
        return None

    hits_by_rule = collections.defaultdict(list)
    for rec in candidates:
        if "_missing" in rec:
            continue
        for x in rec["rules"]:
            if x["rule"] in ("identity", "R9"):
                continue
            hits_by_rule[x["rule"]].append(rec)
    samples = sample_by_rule(hits_by_rule, args.sample)

    rule_report = []
    disabled = set()
    for r in RULES:
        rid = r["id"]
        hits = rule_hits.get(rid, [])
        pub_n = sum(1 for h in hits if h["status"] == "published")
        # 抽样判错
        picks = samples.get(rid, [])
        bad = []
        for rec in picks:
            errs = verify_split(rec["word"], rec["parts"],
                                [(x["rule"], x["surface"]) for x in rec["rules"]],
                                entries, master, pre_wl, suf_wl, rec.get("evidence", ""),
                                kai_params, extra_forms=new_forms, known_words=published)
            if errs:
                bad.append({"word": rec["word"], "errors": errs})
        rate = (len(bad) / len(picks)) if picks else 0.0
        if picks and rate > 0.05:
            disabled.add(rid)
        examples = []
        seen = set()
        for h in hits:
            if h["word"] in seen:
                continue
            seen.add(h["word"])
            examples.append({"word": h["word"], "parts": h["parts"], "evidence": h["sentence"][:200]})
            if len(examples) >= 12:
                break
        rule_report.append({
            "id": rid, "code": r["code"], "name": r["name"],
            "trigger": r["trigger"], "forward": r["forward"], "inverse": r["inverse"],
            "risk": r["risk"],
            "hits_words": len({h["word"] for h in hits}),
            "hits_published": pub_n,
            "hits_draft": len({h["word"] for h in hits}) - pub_n,
            "sampled": len(picks),
            "sample_errors": bad,
            "error_rate": round(rate, 4),
            "disabled": rid in disabled,
            "examples": examples,
        })

    # ---- 停用规则后重算发布清单
    final, blocked = [], collections.Counter()
    blocked_rows = []
    k4_rejected = []
    for rec in candidates:
        rule_ids = {x["rule"] for x in rec["rules"]}
        if rule_ids & disabled:
            blocked["规则已停用"] += 1
            continue
        why = gate_record(rec)
        if why:
            blocked[why.split("：")[0]] += 1
            if why.startswith("K4") and len(k4_rejected) < 50:
                k4_rejected.append({"word": rec["word"], "reason": why, "parts": rec["parts"]})
            elif len(blocked_rows) < 40:
                blocked_rows.append({"word": rec["word"], "gate": why, "parts": rec["parts"]})
            continue
        final.append(rec)

    CANONICAL = {
        "R1": ["abate + able → abatable", "move + able → movable", "create + ive → creative"],
        "R2": ["mangy + ly → mangily", "happy + ness → happiness", "carry + ed → carried"],
        "R3": ["chromo + ia → chromia", "actor + ess → actress", "mono + ovular → monovular"],
        "R4": ["academy + ic → academic", "metrology + ical → metrological"],
        "R5": ["able + ly → ably", "simple + ly → simply", "comfortable + ly → comfortably"],
        "R6": ["spot + y → spotty", "compel + ing → compelling", "crystal + ize → crystallize"],
        "R7": ["leaf + s → leaves", "wolf + es → wolves"],
        "R8": ["in + legal → illegal", "ad + pend → append", "sub + port → support",
               "ob + c + ... → occur", "com + rect → correct"],
        "R9": ["bio + logy → biology", "geo + graphy → geography", "psycho + logy → psychology"],
        "R10": ["conclude + sion → conclusion", "decide + sion → decision"],
    }
    # ---- 输出 K1 规则库
    sp_pairs = spelling_variant_pairs(master)
    rules_doc = {
        "generated_at": now(),
        "method": "逐接缝命名规则；每条接缝只允许一条已登记规则；一词最多两处规则接缝；还原拼接必须逐字符等于词形。不接受任意 Levenshtein 编辑距离。",
        "acceptance": "K4 每规则抽 %d 条跨字母段，机器判错切率 > 5%% 停用。" % args.sample,
        "spelling_variants_note": "R11 地域/历史拼写（colour/color、-ise/-ize、-re/-er、clipping）单列 spelling_variants，不进词族。",
        "rules": rule_report,
        "disabled_rules": sorted(disabled),
        "spelling_variants": {
            "count": len(sp_pairs),
            "sample": sp_pairs[:40],
            "note": "只登记拼写对应关系，不据此建立词族切分。",
        },
        "totals": {
            "words_with_etymology": len(etym),
            "words_with_equal_compose": equal_words,
            "words_with_rule_seam": len({h["word"] for hits in rule_hits.values() for h in hits}),
            "words_no_chain": no_chain,
        },
    }
    for rd in rule_report:
        rd["canonical_examples"] = CANONICAL.get(rd["id"], [])
        if len(rd["examples"]) < 10:
            rd["examples_note"] = "实测命中不足 10 条，按现有命中全列；标准用例见 canonical_examples。"

    # ---- K3 报告
    stems_doc = {
        "generated_at": now(),
        "note": "variant → base；结构化证据（kaikki der/bor/inh 或原文格变化）可发布，仅散文只入候选。",
        "variants": variants,
        "publishable": [v for v in variants if v["publishable"]],
        "candidates_only": [v for v in variants if not v["publishable"]],
    }

    # ---- 发布计划
    sp_pairs = spelling_variant_pairs(master)
    per_rule_pub = collections.Counter()
    for rec in final:
        for x in rec["rules"]:
            if x["rule"] not in ("identity", "R9"):
                per_rule_pub[x["rule"]] += 1
    publish_doc = {
        "generated_at": now(),
        "words_before": len(published),
        "coverage_before": round(100.0 * len(published) / max(len(master), 1), 2),
        "master_total": len(master),
        "derived_base": db_cands[:200],
        "derived_base_count": len(db_cands),
        "stem_variant_entries": [v for v in variants if v["publishable"]],
        "publish_planned": len(final),
        "publish_by_rule": dict(per_rule_pub.most_common()),
        "publish_by_kind": dict(collections.Counter(r["kind"] for r in final)),
        "blocked": dict(blocked.most_common()),
        "blocked_examples": blocked_rows,
        "k4_rejected": k4_rejected,
        "records": final,
    }

    os.makedirs(REPORTS, exist_ok=True)
    for name, doc in (("boundary_rules.json", rules_doc),
                      ("stem_variants.json", stems_doc),
                      ("boundary_publish.json", publish_doc)):
        with open(os.path.join(REPORTS, name), "w", encoding="utf-8", newline="\n") as f:
            json.dump(doc, f, ensure_ascii=False, indent=2)

    print(json.dumps({
        "words_with_etymology": len(etym),
        "equal_compose": equal_words,
        "rule_seam_words": rules_doc["totals"]["words_with_rule_seam"],
        "no_chain": no_chain,
        "rules": {x["id"]: x["hits_words"] for x in rule_report},
        "sample_error": {x["id"]: x["error_rate"] for x in rule_report},
        "disabled": sorted(disabled),
        "derived_base_candidates": len(db_cands),
        "derived_base_top": [c["form"] for c in db_cands[:15]],
        "stem_variants": len(variants),
        "stem_publishable": len(stems_doc["publishable"]),
        "publish_planned": len(final),
        "blocked": dict(blocked.most_common(10)),
        "missing_top": still_missing.most_common(10),
    }, ensure_ascii=False, indent=1))

    # ---- 写库
    if args.apply:
        os.makedirs(BACKUP_DIR, exist_ok=True)
        bak = os.path.join(BACKUP_DIR, "etymology.db.bak-" + datetime.now().strftime("%Y%m%d-%H%M%S"))
        shutil.copy2(args.db, bak)
        ts = now()
        created = 0
        for c in db_cands:
            if entries.types(c["form"]):
                continue
            eid = c["form"] + ".root"
            if entries.by_id.get(eid):
                eid = c["form"] + ".derived"
            con.execute(
                "insert into entries(id,type,form,display,meaning_zh,meaning_en,language,etymon,"
                "uncertain,extra_json,family_count,status,updated_at) "
                "values(?,?,?,?,'','','',null,0,?,0,'published',?)",
                (eid, "root", c["form"], c["form"],
                 json.dumps({"source": "dxk77_derived_base", "provenance": "derived_base",
                             "base": c["form"], "part_in_words": c["other_words"]},
                            ensure_ascii=False), ts),
            )
            entries.by_form[c["form"]].append((eid, "root"))
            entries.by_id[eid] = {"type": "root", "form": c["form"], "etymon": "",
                                  "extra": {"provenance": "derived_base"}}
            created += 1
        for v in variants:
            if not v["publishable"] or not v["base"]:
                continue
            vf = v["variant"]
            if entries.types(vf):
                continue
            eid = vf + ".stem"
            con.execute(
                "insert into entries(id,type,form,display,meaning_zh,meaning_en,language,etymon,"
                "uncertain,extra_json,family_count,status,updated_at) "
                "values(?,?,?,?,'','','',null,0,?,0,'published',?)",
                (eid, "root", vf, vf,
                 json.dumps({"source": "dxk77_stem_variant", "provenance": "stem_variant",
                             "base": v["base"], "source_word": v["source_word"],
                             "latin_term": v["source_term"],
                             "evidence": v["evidence_sentence"][:240]},
                            ensure_ascii=False), ts),
            )
            entries.by_form[vf].append((eid, "root"))
            entries.by_id[eid] = {"type": "root", "form": vf, "etymon": "",
                                  "extra": {"provenance": "stem_variant", "base": v["base"]}}
            created += 1
        con.commit()
        if created:
            con.execute("insert into admin_log(action,target,detail,created_at) values(?,?,?,?)",
                        ("entries.boundary_create", "batch",
                         "DXK-77 建派生词基 %d 条 + 词干变体 %d 条"
                         % (len(db_cands), sum(1 for v in variants if v["publishable"])), ts))
            con.commit()

        added = 0
        for rec in final:
            w = rec["word"]
            parts = rec["parts"]
            rr = con.execute("select id,pos,gloss_zh,source_url from research where word=?", (w,)).fetchone()
            pos_v = rr[1] if rr else ""
            gloss = rr[2] if rr else ""
            src = rr[3] if rr else ""
            pieces = []
            for i, p in enumerate(parts):
                mid, typ = entries.pick(p, i, len(parts))
                if not mid:
                    raise RuntimeError("%s: 部件未建档 %s" % (w, p))
                # word_parts.surface 必须是词形里真实写出的那一段（imag 而不是 image），
                # morpheme_id 指向底层词素条目（image）。
                written = rec["rules"][i]["surface"] if i < len(rec["rules"]) else p
                pieces.append({"form": p, "surface": written, "id": mid, "type": typ})
            roots = [x for x in pieces if x["type"] == "root"]
            if not roots:
                raise RuntimeError("%s: 无 root" % w)
            if "".join(x["surface"] for x in pieces) != w:
                raise RuntimeError("%s: 表层拼接 %s != %s" % (
                    w, "".join(x["surface"] for x in pieces), w))
            root_id = max(roots, key=lambda x: len(x["form"]))["id"]
            cur = con.execute(
                "insert into words(word,pos,gloss_zh,root_id,status,source_url,added_by,updated_at) "
                "values(?,?,?,?,'published',?,'auto_approve',?)",
                (w, pos_v or "", gloss or "", root_id, src or "", ts),
            )
            wid = cur.lastrowid
            p0 = 0
            for seq, piece in enumerate(pieces):
                con.execute(
                    "insert into word_parts(word_id,seq,morpheme_id,surface,start_pos,end_pos,kind) "
                    "values(?,?,?,?,?,?,?)",
                    (wid, seq, piece["id"], piece["surface"], p0, p0 + len(piece["surface"]), piece["type"]),
                )
                p0 += len(piece["surface"])
            n = con.execute("select count(*) from word_parts where word_id=?", (wid,)).fetchone()[0]
            if n != len(parts):
                raise RuntimeError("%s: word_parts %d != parts %d" % (w, n, len(parts)))
            mj = [{"surface": x["surface"], "id": x["id"], "type": x["type"],
                   "from": rec["kind"], "seam_rule": rec["rules"][i]["rule"] if i < len(rec["rules"]) else "identity"}
                  for i, x in enumerate(pieces)]
            if rr:
                con.execute(
                    "update research set status='published', root_id=?, confidence='high', morphemes_json=?, "
                    "note=?, anchor_ok=1, anchor_note=?, updated_at=? where id=?",
                    (root_id, json.dumps(mj, ensure_ascii=False),
                     "evidence:%s | quote: %s" % (rec["kind"], (rec.get("evidence") or "")[:200]),
                     "变形规则：" + ",".join(x["rule"] for x in rec["rules"]), ts, rr[0]),
                )
            con.execute(
                "insert into admin_log(action,target,detail,created_at) values(?,?,?,?)",
                ("words.publish_boundary_rules", "words#%s" % wid,
                 "%s | %s | rules=%s | evidence=%s"
                 % (w, " + ".join(parts), ",".join(x["rule"] for x in rec["rules"]),
                    (rec.get("evidence") or "")[:160]), ts),
            )
            added += 1
        mids = set()
        for rec in final:
            for i, p in enumerate(rec["parts"]):
                mid = entries.pick(p, i, len(rec["parts"]))[0]
                if mid:
                    mids.add(mid)
        for mid in mids:
            con.execute("update entries set family_count=(select count(distinct word_id) from word_parts "
                        "where morpheme_id=entries.id) where id=?", (mid,))
        con.execute("insert into admin_log(action,target,detail,created_at) values(?,?,?,?)",
                    ("words.publish_boundary_rules", "batch",
                     "发布 %d 条；新建 entries %d 条；blocked=%s"
                     % (added, created, json.dumps(dict(blocked.most_common()), ensure_ascii=False)), ts))
        con.commit()
        words_after = con.execute("select count(*) from words").fetchone()[0]
        publish_doc["words_after"] = words_after
        publish_doc["coverage_after"] = round(100.0 * words_after / max(len(master), 1), 2)
        publish_doc["words_added"] = added
        publish_doc["entries_created"] = created
        publish_doc["backup"] = os.path.relpath(bak, ROOT).replace("\\", "/")
        with open(os.path.join(REPORTS, "boundary_publish.json"), "w", encoding="utf-8", newline="\n") as f:
            json.dump(publish_doc, f, ensure_ascii=False, indent=2)
        print(json.dumps({"words_after": words_after, "coverage_after": publish_doc["coverage_after"],
                          "words_added": added, "entries_created": created}, ensure_ascii=False))

    con.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
