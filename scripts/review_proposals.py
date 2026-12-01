"""提案自动审核 + 自动建档（全自动，无人工档）。

依据（维护者 2026-12-01 授权，见 issue DXK-65）：
  A. 提案 → entries 必须全条件满足，缺一条留提案：
     1. 原文非空，且候选词形在原文里逐字出现（忽略大小写，允许连字符变体）；
     2. source_url 可打开且指向具体词条页；
     3. 语言阶段在原文里明写，不靠推断；
     4. 与现有 entries 归一化后不重名；
     5. 至少能回填 ≥2 条已有草稿的切分（单条支撑视为噪声）；
     6. 写入前备份库，写入后 evidence 记一条并记 admin_log；
     7. 单次新增 ≤200。
  抽检：建档后随机抽 10%（不足 3 条抽 3 条）重抓 source_url，校验 quote 仍是
  Etymology 段子串；不通过率 >10% 则整批回滚并写 admin_log。

用法：
  python scripts/review_proposals.py --dry-run
  python scripts/review_proposals.py --apply --limit 200
"""
from __future__ import annotations

import argparse
import json
import os
import random
import re
import shutil
import sqlite3
import sys
import time
import unicodedata
import urllib.request
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

_MASTER: set[str] | None = None


def master_words() -> set[str]:
    """master.txt 的自由词集合（用于复合词守卫：两自由词直接拼接不是词根词缀结构）。"""
    global _MASTER
    if _MASTER is None:
        path = os.path.join(ROOT, "data", "wordlists", "master.txt")
        try:
            with open(path, encoding="utf-8") as f:
                _MASTER = {w.strip().lower() for w in f if w.strip()}
        except FileNotFoundError:
            _MASTER = set()
    return _MASTER


_AFFIX_FORMS: set[str] | None = None


def two_free_word_compound(word: str, surfs: list[str], pids: list, known: dict,
                           etymology_en: str = "") -> bool:
    """两部件都是自由词且本词构词式里没有连字符证据 → 复合词。

    自由词 = master.txt 内 + 该部件在本词构词式中没有写成 `X-` / `-X`。
    kaikki 词缀白名单只用于定类型，不参与判复合——`-work`/`-way`/`-ball` 有后缀词条，
    但 network/highway/football 里它们是自由词中心语。
    """
    if len(surfs) != 2:
        return False
    mw = master_words()
    roles = {k: v for k, v in expr_roles(etymology_en or "", word).items()
             if v in ("prefix", "suffix")}
    if not all(s in mw and s not in roles for s in surfs):
        return False
    return not any(known.get(i) in ("prefix", "suffix") for i in pids if i)


def kaikki_affix_forms() -> set[str]:
    """kaikki 标注为 Prefix/Suffix/Combining form 的词形。

    WordNet 的 master.txt 收 pel/phon/vi/t/s 这类单位词与字母，不能单独判「自由词」；
    自由词 = master 内 且 没有 kaikki 词缀/组合形式标注。
    """
    global _AFFIX_FORMS
    if _AFFIX_FORMS is None:
        path = os.path.join(ROOT, "_work", "affix_whitelist.json")
        try:
            counts = json.load(open(path, encoding="utf-8")).get("counts") or {}
            _AFFIX_FORMS = {str(w).strip().strip("-").lower()
                            for k in ("prefix", "suffix") for w in (counts.get(k) or {})}
        except (FileNotFoundError, json.JSONDecodeError):
            _AFFIX_FORMS = set()
    return _AFFIX_FORMS

import research  # noqa: E402
from cleanup_entry_types import expr_roles  # noqa: E402
import wiki  # noqa: E402
import language_map  # noqa: E402

DB = os.path.join(ROOT, "data", "db", "etymology.db")
PROPOSAL_DIR = os.path.join(ROOT, "data", "proposals", "morphemes")
BACKUP_DIR = os.path.join(ROOT, "_work", "backups")
MAX_BATCH = 200
LANG_HINT_OK = {
    "Latin", "Late Latin", "Medieval Latin", "Vulgar Latin", "Old Latin",
    "Greek", "Ancient Greek", "Koine Greek", "Byzantine Greek",
    "Old English", "Middle English", "English",
    "Old French", "Middle French", "French", "Anglo-Norman",
    "Old Norse", "Old High German", "Middle High German", "German",
    "Middle Dutch", "Dutch", "Old Irish", "Irish", "Welsh",
    "Proto-Indo-European", "Proto-Germanic", "Proto-Italic", "Proto-Hellenic",
    "Italian", "Spanish", "Arabic", "Persian", "Hebrew", "Sanskrit",
}


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def norm_form(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]", "", s.lower())


def parse_proposal(path: str) -> dict:
    txt = open(path, encoding="utf-8").read()
    parts = txt.split("---")
    fm_txt = parts[1] if len(parts) > 2 else ""
    fm = {}
    for line in fm_txt.splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            fm[k.strip()] = v.split("#")[0].strip()
    quote = re.search(r"^> (.*)$", txt, re.M)
    fm["_path"] = os.path.relpath(path, ROOT).replace("\\", "/")
    fm["_quote"] = quote.group(1).strip() if quote else ""
    fm["_body"] = txt
    return fm


def db() -> sqlite3.Connection:
    con = sqlite3.connect(DB, timeout=20)
    con.row_factory = sqlite3.Row
    return con


def source_text(con, page: str, live: bool = False) -> tuple[str, str]:
    """返回 (原文, 来源标记)。优先用库里已抓的原文，词素页等库外页面走实时抓取。"""
    if not live:
        row = con.execute("select etymology_en from research where word=?", (page,)).fetchone()
        if row and (row[0] or "").strip():
            return row[0], "db"
    try:
        rec = wiki.get_etymology("en.wiktionary.org", page, "English")
        if rec.get("text"):
            return research.clean_etymology_text(rec["text"]), "live"
    except Exception:
        pass
    return "", "none"


def page_url_ok(url: str, page: str) -> bool:
    if not url or "en.wiktionary.org/wiki/" not in url:
        return False
    tail = url.rsplit("/wiki/", 1)[-1]
    return tail.replace("_", " ").lower() == page.replace("_", " ").lower()


def fetch_page(url: str) -> tuple[bool, str]:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "EtymologyKB/1.0 (educational research)"})
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status == 200, ""
    except Exception as e:
        return False, str(e)[:120]


def form_in_text(form: str, text: str) -> bool:
    """忽略大小写；允许连字符变体（form 的连字符可出现在单词里）。"""
    if not form or not text:
        return False
    low = text.lower()
    f = form.lower().strip("-")
    if f in low:
        return True
    bare = norm_form(f)
    if not bare:
        return False
    # 允许原文把词素写成 -rog- / rog- / ab- 这类带连字符形式
    pat = r"(?<![a-z])" + r"-?".join(re.escape(x) for x in bare) + r"(?![a-z])"
    return re.search(pat, low) is not None


def count_coverable(con, form: str, seg_form: str = "", typ: str = "root") -> int:
    """能回填多少条已有草稿：词形必须出现在合法的词素位置（前缀词首、后缀词尾、词根词中）。"""
    keys = {norm_form(form), norm_form(seg_form or "")}
    keys = {k for k in keys if len(k) >= 3}
    if not keys:
        return 0
    n = 0
    for (word,) in con.execute("select word from research"):
        w = norm_form(word)
        for k in keys:
            if typ == "prefix" and w.startswith(k) and len(k) < len(w):
                n += 1
                break
            if typ == "suffix" and w.endswith(k) and len(k) < len(w):
                n += 1
                break
            if typ not in ("prefix", "suffix") and k in w[1:-1]:
                n += 1
                break
    return n


def existing_forms(con) -> dict[str, str]:
    out = {}
    for r in con.execute("select id,type,form,coalesce(extra_json,'') from entries"):
        out[norm_form(r["form"])] = r["id"]
        out[norm_form(r["id"])] = r["id"]
        try:
            for v in json.loads(r["extra_json"] or "{}").get("variants", []) or []:
                out[norm_form(str(v))] = r["id"]
        except Exception:
            pass
    return out


def evaluate(con, p: dict, live_fetch: bool = True) -> dict:
    """返回 {ok, reasons[], facts{}}。"""
    reasons = []
    form = p.get("form", "")
    page = p.get("source_page", "")
    url = p.get("source_url", "")
    lang = p.get("language", "")
    seg = p.get("segment_form", "")

    text, src = source_text(con, page, live=live_fetch)
    quote = p.get("_quote", "")

    if not text:
        reasons.append("原文缺失（库内无 etymology_en 且实时抓取失败）")
    else:
        if not form_in_text(form, text):
            reasons.append(f"候选词形 {form} 未在原文逐字出现")
        if quote and not (quote in text or quote in research.clean_etymology_text(text)):
            reasons.append("提案里的原文摘录与原文不逐字一致")

    ok_url, err = fetch_page(url) if url else (False, "无 URL")
    if not ok_url:
        reasons.append(f"source_url 打不开（{err or 'HTTP 非 200'}）")
    elif not page_url_ok(url, page):
        reasons.append("source_url 未指向对应词条页")

    if not lang or lang in ("待核实", "unknown", "?"):
        reasons.append("语言阶段未在原文明确")
    elif text:
        # 语言标签可能是中文（拉丁语）或英文（Latin），统一映射后与 etymology_en 比对
        cand = language_map.to_en(lang)
        if not any(part.lower() in text.lower() for part in cand.split(" / ") if part):
            reasons.append(f"语言阶段 {lang}（{cand}）未在原文出现")

    ex = existing_forms(con)
    if norm_form(form) in ex or norm_form(p.get("id", "")) in ex:
        reasons.append("与现有 entries 归一化后重名")

    cover = count_coverable(con, form, seg, p.get("type", "root"))
    if cover < 2:
        reasons.append(f"只能回填 {cover} 条草稿（要求 ≥2）")

    return {
        "ok": not reasons,
        "reasons": reasons,
        "facts": {"source": src, "coverable": cover, "lang": lang, "type": p.get("type", "")},
        "proposal": p,
    }


def apply_batch(con, passed: list[dict], dry_run: bool) -> dict:
    """写 entries + evidence + admin_log，然后重切分并结构发布。"""
    if dry_run:
        return {"inserted": 0, "dry_run": True}
    os.makedirs(BACKUP_DIR, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = os.path.join(BACKUP_DIR, f"etymology.db.bak-{stamp}")
    con.close()
    shutil.copy2(DB, backup)
    con = db()
    inserted = []
    for r in passed[:MAX_BATCH]:
        p = r["proposal"]
        pid = p.get("id") or norm_form(p["form"])
        con.execute(
            """INSERT OR REPLACE INTO entries(id,type,form,display,meaning_zh,meaning_en,language,etymon,
                 origin_zh,chain_json,uncertain,extra_json,family_count,status,updated_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                pid, p.get("type", "root"), p["form"], p["form"], "", "", p.get("language", ""),
                p["form"], "", "[]", 0,
                json.dumps({"source": "auto_approve", "proposal": p["_path"], "segment_form": p.get("segment_form", "")}, ensure_ascii=False),
                0, "published", now(),
            ),
        )
        con.execute(
            """INSERT INTO evidence(entry_id,label,site,page,quote,retrieved_at,url,tier,status,note,added_by,updated_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                pid, "维基词典 · 词素词源", "en.wiktionary.org", p.get("source_page", ""),
                p.get("_quote", ""), p.get("retrieved_at", ""), p.get("source_url", ""),
                "community", "published", "auto_approve 自动建档", "auto_approve", now(),
            ),
        )
        con.execute(
            "INSERT INTO admin_log(action,target,detail,created_at) VALUES(?,?,?,?)",
            ("entries.auto_create", f"entry:{pid}", json.dumps({"form": p["form"], "type": p.get("type"), "proposal": p["_path"]}, ensure_ascii=False), now()),
        )
        inserted.append(pid)
    con.commit()
    return {"inserted": len(inserted), "backup": os.path.relpath(backup, ROOT).replace("\\", "/"), "ids": inserted}


def resegment(con) -> dict:
    """用新词库重切所有 draft，并更新 morphemes_json / root_id / confidence（只动这三列）。"""
    catalog = research.load_catalog(con)
    rows = [dict(r) for r in con.execute("select id,word from research where status='draft'")]
    changed = 0
    dist: dict[str, int] = {}
    for r in rows:
        pieces, cov = research.segment(r["word"], catalog)
        root = research.pick_root(pieces)
        if not root:
            pieces = []
        conf = "low"
        if root and cov >= 0.85:
            conf = "high"
        elif root and cov >= 0.65:
            conf = "medium"
        con.execute(
            "update research set morphemes_json=?, root_id=?, confidence=? where id=?",
            (json.dumps(pieces, ensure_ascii=False), root, conf, r["id"]),
        )
        changed += 1
        dist[conf] = dist.get(conf, 0) + 1
    con.commit()
    return {"resegmented": changed, "confidence": dist}


def publish_structurally(con, limit: int = 10000, gate: str = "anchored") -> dict:
    """结构门自动发布：不设 confidence 人工档。

    gate="anchored"（默认）：额外要求词根在 etymology_en 里以词素位置出现，
    避免贪心最长匹配把碰巧的子串当词根（第 2 节第 4 条：不得硬拆）。
    gate="structural"：只按结构判定，不查原文锚定。
    """
    import evidence_gate  # 延迟导入，避免循环

    known = {r["id"]: r["type"] for r in con.execute("select id,type from entries")}
    rows = [dict(r) for r in con.execute("select * from research where status='draft' limit ?", (limit,))]
    published = added = kept = 0
    reasons: dict[str, int] = {}
    for rec in rows:
        word = rec["word"].lower()
        if "-" in word:
            reasons["含连字符复合词"] = reasons.get("含连字符复合词", 0) + 1
            continue
        parts = json.loads(rec["morphemes_json"] or "[]")
        en = (rec["etymology_en"] or "").strip()
        if not en or en.startswith("Etymology tree"):
            reasons["原文为空或导航碎片"] = reasons.get("原文为空或导航碎片", 0) + 1
            continue
        if not rec["source_url"] or "/wiki/" not in (rec["source_url"] or ""):
            reasons["来源链接缺失"] = reasons.get("来源链接缺失", 0) + 1
            continue
        if not parts:
            reasons["无可用切分"] = reasons.get("无可用切分", 0) + 1
            continue
        if "".join(str(p.get("surface", "")) for p in parts).lower() != word:
            reasons["切分拼不回单词"] = reasons.get("切分拼不回单词", 0) + 1
            continue
        if any(p.get("id") and p["id"] not in known for p in parts):
            reasons["切分含库外词素"] = reasons.get("切分含库外词素", 0) + 1
            continue
        roots = [p["id"] for p in parts if p.get("id") and known.get(p["id"]) == "root"]
        if not roots:
            reasons["无库内词根"] = reasons.get("无库内词根", 0) + 1
            continue
        if len(parts) == 2:
            surfs = [str(p.get("surface", "")).lower() for p in parts]
            pids = [p.get("id") for p in parts]
            if two_free_word_compound(word, surfs, pids, known, rec["etymology_en"] or ""):
                reasons["复合词（两自由词）"] = reasons.get("复合词（两自由词）", 0) + 1
                continue
        ok_res, why_res = research.residue_ok(parts, word)
        if not ok_res:
            reasons["残留过大（%s）" % why_res] = reasons.get("残留过大（%s）" % why_res, 0) + 1
            continue
        is_anc, why_anc = evidence_gate.ancestor_guard(con, rec["root_id"], rec["etymology_en"] or "", parts)
        if is_anc:
            reasons["整词祖先"] = reasons.get("整词祖先", 0) + 1
            continue
        root_id = max(roots, key=lambda i: max(len(p["surface"]) for p in parts if p.get("id") == i))
        if gate == "anchored":
            # 证据择一 + 结构全过（维护者 2026-12-01）：
            # ① 模板部件 ② 连字符词素 ③ etymon 命中；结构条件另判。
            tpl = None
            trow = con.execute("select parts_json from word_templates where word=?", (word,)).fetchone()
            if trow:
                try:
                    tpl = json.loads(trow["parts_json"])
                except Exception:
                    tpl = None
            kind = evidence_gate.evidence_kind(con, word, parts, rec["etymology_en"] or "", root_id, tpl)
            if not kind:
                reasons["无证据（模板/连字符/etymon 都不成立）"] = reasons.get("无证据（模板/连字符/etymon 都不成立）", 0) + 1
                continue
            rec["_evidence"] = kind
        old = con.execute("select id from words where word=?", (word,)).fetchone()
        if old:
            kept += 1
            continue
        cur = con.execute(
            "INSERT INTO words(word,pos,gloss_zh,root_id,status,source_url,added_by,updated_at) VALUES(?,?,?,?,?,?,?,?)",
            (word, rec["pos"] or "", rec["gloss_zh"] or "", root_id, "published", rec["source_url"], "auto_approve", now()),
        )
        wid = cur.lastrowid
        pos = 0
        for seq, p in enumerate(parts):
            mid = p.get("id")
            surface = p.get("surface", "")
            con.execute(
                "INSERT INTO word_parts(word_id,seq,morpheme_id,surface,start_pos,end_pos,kind) VALUES(?,?,?,?,?,?,?)",
                (wid, seq, mid, surface, pos, pos + len(surface), known.get(mid, "link") if mid else "link"),
            )
            pos += len(surface)
        for mid in {p.get("id") for p in parts if p.get("id")}:
            con.execute(
                "update entries set family_count=(select count(distinct word_id) from word_parts where morpheme_id=entries.id) where id=?",
                (mid,),
            )
        con.execute("update research set status='published', root_id=?, updated_at=? where id=?", (root_id, now(), rec["id"]))
        con.execute(
            "INSERT INTO admin_log(action,target,detail,created_at) VALUES(?,?,?,?)",
            ("research.auto_publish", f"research#{rec['id']}", f"{word} -> root {root_id}", now()),
        )
        published += 1
        added += 1
    con.commit()
    return {"published": published, "added": added, "already": kept, "blocked": reasons}


def spot_check(con, passed: list[dict], ratio: float = 0.10) -> dict:
    n = max(3, int(len(passed) * ratio)) if passed else 0
    n = min(n, len(passed))
    picks = random.sample(passed, n) if n else []
    fails = []
    for r in picks:
        p = r["proposal"]
        time.sleep(1.0)
        text, src = source_text(con, p.get("source_page", ""), live=True)
        quote = p.get("_quote", "")
        if not text or (quote and quote not in text):
            fails.append({"id": p.get("id"), "page": p.get("source_page"), "src": src})
    rate = len(fails) / max(len(picks), 1)
    return {"checked": len(picks), "failed": len(fails), "fail_rate": round(rate, 3), "fails": fails}


def main() -> int:
    ap = argparse.ArgumentParser(description="提案自动审核 + 自动建档")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--dir", default=PROPOSAL_DIR)
    ap.add_argument("--limit", type=int, default=MAX_BATCH)
    ap.add_argument("--gate", choices=["anchored", "structural"], default="anchored")
    ap.add_argument("--no-fetch", action="store_true", help="跳过实时抓取校验（只做本地判定）")
    ap.add_argument("--out", default=os.path.join(ROOT, "_work", "review_report.json"))
    args = ap.parse_args()
    if not (args.dry_run or args.apply):
        args.dry_run = True

    files = sorted(
        os.path.join(args.dir, f) for f in os.listdir(args.dir) if f.endswith(".md") and f != "README.md"
    )
    con = db()
    results = []
    for path in files:
        p = parse_proposal(path)
        if p.get("status") == "approved":
            continue
        r = evaluate(con, p, live_fetch=not args.no_fetch)
        results.append(r)
        time.sleep(0.8)

    passed = [r for r in results if r["ok"]]
    rejected = [r for r in results if not r["ok"]]
    reason_dist: dict[str, int] = {}
    for r in rejected:
        for reason in r["reasons"]:
            key = re.sub(r"（.*", "", reason)
            key = re.sub(r"^候选词形 .* 未在原文逐字出现$", "候选词形未在原文逐字出现", key)
            key = re.sub(r"^只能回填 \d+ 条草稿.*$", "可回填草稿 <2", key)
            key = re.sub(r"^语言阶段 .* 未在原文出现$", "语言阶段未在原文出现", key)
            reason_dist[key] = reason_dist.get(key, 0) + 1

    report = {
        "mode": "apply" if args.apply else "dry-run",
        "proposals": len(results),
        "passed": len(passed),
        "rejected": len(rejected),
        "reject_reasons": reason_dist,
        "passed_detail": [
            {"id": r["proposal"].get("id"), "form": r["proposal"].get("form"), "type": r["proposal"].get("type"),
             "coverable": r["facts"]["coverable"], "source": r["facts"]["source"]}
            for r in passed
        ],
        "rejected_detail": [
            {"id": r["proposal"].get("id"), "form": r["proposal"].get("form"), "reasons": r["reasons"]}
            for r in rejected
        ],
    }

    if args.apply and passed:
        w = apply_batch(con, passed, dry_run=False)
        con = db()
        report["write"] = {k: v for k, v in w.items() if k != "ids"}
        report["resegment"] = resegment(con)
        report["publish"] = publish_structurally(con, gate=args.gate)
        report["spot_check"] = spot_check(con, passed)
        if report["spot_check"]["fail_rate"] > 0.10:
            report["rollback"] = True
            con.close()
            shutil.copy2(os.path.join(ROOT, w["backup"]), DB)
            con = db()
            con.execute(
                "INSERT INTO admin_log(action,target,detail,created_at) VALUES(?,?,?,?)",
                ("entries.auto_rollback", f"batch:{w['backup']}", f"抽检不通过率 {report['spot_check']['fail_rate']}", now()),
            )
            con.commit()
        else:
            report["rollback"] = False

    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    con.close()
    print(json.dumps({k: report[k] for k in ("mode", "proposals", "passed", "rejected", "reject_reasons")}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
