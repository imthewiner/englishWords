"""
单词探源服务（标准库实现）。

流程：
1. 查本地库是否已有该词；
2. 没有则抓取 Wiktionary 英语词源章节（带缓存与限速）；
3. 用库内已有的词根/词缀做最长匹配切分，给出可信度；
4. 若配置了 OpenAI 兼容接口，则让模型在“只能依据原文”的约束下写中文摘要；
5. 以 draft 状态写入 research 表，等待后台审核发布。

环境变量（均为可选）：
  ETYMOLOGY_AI_BASE   默认 https://api.openai.com/v1
  ETYMOLOGY_AI_KEY    API Key；不配置则只保留原文，不生成中文
  ETYMOLOGY_AI_MODEL  默认 gpt-4o-mini
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import sys
import threading
import time
import urllib.request
from datetime import datetime
from typing import Any

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import wiki  # noqa: E402

DB_PATH = os.path.join(ROOT, "data", "db", "etymology.db")
WIKT = "en.wiktionary.org"
UA = "EtymologyKB/1.0 (educational research; contact: local)"


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def connect() -> sqlite3.Connection:
    con = sqlite3.connect(DB_PATH, timeout=20)
    con.row_factory = sqlite3.Row
    return con


def normalize(word: str) -> str:
    w = (word or "").strip().lower()
    w = w.strip(".,;:!?\"'“”‘’()（）[]")
    return w


# ---------------- 词素目录 ----------------
def load_catalog(con: sqlite3.Connection) -> list[tuple[str, str, str]]:
    """返回 [(form_lower, entry_id, type)]，按长度倒序，供最长匹配。

    类型约束（维护者 2026-12-01）：与任何已有 prefix/suffix 同形的词素，
    不得作为 root 参与切分（`ment` vs `-ment`、`nes`/`abs` 这类误切源头）。
    """
    rows = [dict(r) for r in con.execute("select id,type,form,extra_json from entries")]
    affix_forms: set[str] = set()
    for r in rows:
        if r["type"] not in ("prefix", "suffix"):
            continue
        affix_forms.add(str(r["form"]).strip().strip("-").lower())
        try:
            for v in json.loads(r["extra_json"] or "{}").get("variants", []) or []:
                affix_forms.add(str(v).strip().strip("-").lower())
        except Exception:
            pass

    items: list[tuple[str, str, str]] = []
    for row in rows:
        forms = [row["form"]]
        extra: dict = {}
        try:
            extra = json.loads(row["extra_json"] or "{}")
            forms += extra.get("variants", []) or []
        except Exception:
            extra = {}
        df = extra.get("df")
        for f in forms:
            f = str(f).strip().strip("-").lower()
            if len(f) < 2:
                # 单字母后缀 s / y（df 43 / 102）必须进 catalog，
                # 否则 marbles → marble|s 会被算成「1 个真词素」而误挡（维护者 2026-12-01）
                if not (f in ("s", "y") and row["type"] == "suffix" and (df is None or df >= 30)):
                    continue
            if " " in f or not f.isalpha():
                continue
            if row["type"] == "root" and f in affix_forms and not extra.get("polyvalent"):
                # 类型约束（维护者 2026-12-01 二次定调）：与词缀同形的词素默认不得当 root（ment/nes 那类假根由此挡住）；
                # 但标了 polyvalent 的两栖词形放行——pyro- 既是前缀，也是 pyrogenic 的根，英语不排斥一个词形两种身份。
                continue
            items.append((f, row["id"], row["type"]))
    # 去重，保留最长
    seen: dict[tuple[str, str], str] = {}
    for f, i, t in items:
        seen[(f, i)] = t
    items = [(f, i, t) for (f, i), t in seen.items()]
    items.sort(key=lambda x: -len(x[0]))
    return items


def segment(word: str, catalog: list[tuple[str, str, str]]) -> tuple[list[dict], float]:
    """DP 最小残留切分（维护者 2026-12-01 定）。

    目标：未覆盖字母数最少；同分时匹配字母数最多（等价于尽量用长词素）。
    贪心只看「当前位置最长」，会在 abnormal 里先吃 norma 留下 l；
    DP 会选 norm + al，因为未覆盖只剩 ab（2 个字母）。
    位置约束不变：前缀只在词首、后缀只在词尾、词根长度 ≥3。
    """
    low = word.lower()
    n = len(low)
    INF = (10 ** 6, 0)
    # best[i] = (未覆盖字母数, -已匹配字母数, -片段数, 片段列表)
    # 第三项用于平局裁决：覆盖与匹配长度都相同时，优先更细的分解
    # （否则 abnormal 会被整词 normal 吃掉，得不到 ab|norm|al）。
    best: list[tuple[int, int, int, list[dict]] | None] = [None] * (n + 1)
    best[0] = (0, 0, 0, [])
    for i in range(n):
        cur = best[i]
        if cur is None:
            continue
        uncovered, neg_matched, neg_parts, pieces = cur
        # 1) 单字母未匹配
        cand = (
            uncovered + 1,
            neg_matched,
            neg_parts - 1,
            pieces + [{"surface": low[i], "id": None, "type": "link"}],
        )
        nxt = best[i + 1]
        if nxt is None or cand[:3] < nxt[:3]:
            best[i + 1] = cand
        # 2) 词素匹配
        for form, mid, typ in catalog:
            if not low.startswith(form, i):
                continue
            if typ == "prefix" and i != 0:
                continue
            if typ == "suffix" and i + len(form) != n:
                continue
            if typ == "root" and len(form) < 3:
                continue
            # 禁止自匹配（维护者 2026-12-01）：一个词不得以自身作为唯一部件
            if i == 0 and i + len(form) == n and form == low:
                continue
            j = i + len(form)
            cand = (
                uncovered,
                neg_matched - len(form),
                neg_parts - 1,
                pieces + [{"surface": word[i:j], "id": mid, "type": typ}],
            )
            nxt = best[j]
            if nxt is None or cand[:3] < nxt[:3]:
                best[j] = cand
    if best[n] is None:
        return [], 0.0
    uncovered, neg_matched, _neg_parts, raw = best[n]
    # 合并连续未匹配字符
    merged: list[dict] = []
    for p in raw:
        if p["id"] is None and merged and merged[-1]["id"] is None:
            merged[-1]["surface"] += p["surface"]
        else:
            merged.append(p)
    # 禁止自匹配（维护者 2026-12-01）：单部件且该部件就是整词本身，判切分失败，
    # 不再让「词形自己当词根」吃满覆盖率（abnormal→abnormal 这类退化）。
    if len(merged) == 1 and merged[0].get("id") and str(merged[0]["surface"]).lower() == low:
        return [], 0.0
    coverage = (-neg_matched) / max(n, 1)
    return merged, coverage


def residue_stats(pieces: list[dict], word: str) -> tuple[int, int, float]:
    """未匹配片段（link）的最长长度、总长度、占词长比例。"""
    links = [p for p in pieces if not p.get("id")]
    longest = max((len(str(p.get("surface", ""))) for p in links), default=0)
    total = sum(len(str(p.get("surface", ""))) for p in links)
    return longest, total, total / max(len(word), 1)


VOWELS = set("aeiouy")


def residue_ok(
    pieces: list[dict],
    word: str,
    max_link: int = 3,
    max_ratio: float = 0.30,
    min_morphemes: int = 2,
) -> tuple[bool, str]:
    """最小残留约束（维护者 2026-12-01 二次修订）：
    - 非元音单字母残留一律拒（只允许 a/e/i/o/u/y 当连接段）；
    - 真词素（有 id 的部件）必须 ≥2；
    - 任一未匹配段 ≥3 个字母 → 拒；
    - 全词残留 ≥ 词长 30% → 拒；
    - 元音单字母连接段（-l-、-o-）属正常构词现象，不计入总残留。

    单靠「单字母 link 计入残留」挡不住 heat（1/4=25% < 30%），
    要挡的是「非元音单字母」，不是「单字母」。
    """
    links = [p for p in pieces if not p.get("id")]
    morphemes = [p for p in pieces if p.get("id")]
    for p in links:
        s = str(p.get("surface", ""))
        if len(s) == 1 and s.lower() not in VOWELS:
            return False, "非元音单字母残留（%s）" % s
    if len(morphemes) < min_morphemes:
        return False, "真词素不足（%d < %d）" % (len(morphemes), min_morphemes)
    longest = max((len(str(p.get("surface", ""))) for p in links), default=0)
    total = sum(len(str(p.get("surface", ""))) for p in links if len(str(p.get("surface", ""))) > 1)
    ratio = total / max(len(word), 1)
    if longest >= max_link:
        return False, "单段残留 %d 个字母" % longest
    if ratio >= max_ratio:
        return False, "残留占词长 %.0f%%" % (ratio * 100)
    return True, "ok"


def pick_root(pieces: list[dict]) -> str | None:
    roots = [p for p in pieces if p.get("type") == "root" and p.get("id")]
    if not roots:
        return None
    return max(roots, key=lambda p: len(p["surface"]))["id"]


# ---------------- 抓取 ----------------
def clean_etymology_text(text: str) -> str:
    """去掉 Wiktionary 的 Etymology tree 导航块，只保留成句的散文。"""
    text = re.sub(r"[\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]", "", text)
    text = re.sub(r"Etymology tree", " ", text)
    lines = [re.sub(r"\s+", " ", l).strip() for l in text.splitlines()]
    prose = [l for l in lines if len(l) >= 70 and len(l.split()) >= 8]
    if prose:
        return " ".join(prose)[:3000]
    # 退路：挑长句
    flat = re.sub(r"\s+", " ", text).strip()
    sents = re.split(r"(?<=[.!?])\s+", flat)
    out = [s for s in sents if len(s) >= 70]
    return " ".join(out)[:3000] or flat[:1200]


def fetch_etymology(word: str) -> dict[str, Any]:
    candidates = [word, word.lower(), word.capitalize()]
    last_err = ""
    for page in dict.fromkeys(candidates):
        for lang in ("English", None):
            try:
                rec = wiki.get_etymology(WIKT, page, lang)
            except Exception as e:  # 404 / 网络错误
                last_err = str(e)
                continue
            if rec.get("text"):
                text = re.sub(r"\s+\n", "\n", rec["text"]).strip()
                text = clean_etymology_text(text)
                return {
                    "page": page,
                    "lang": lang or "auto",
                    "text": text[:4000],
                    "url": rec["url"],
                }
    return {"page": "", "lang": "", "text": "", "url": "", "error": last_err}


# ---------------- AI 总结（可选） ----------------
def ai_enabled() -> bool:
    return bool(os.environ.get("ETYMOLOGY_AI_KEY"))


def ai_summary(word: str, source_text: str) -> dict[str, Any] | None:
    key = os.environ.get("ETYMOLOGY_AI_KEY")
    if not key:
        return None
    base = os.environ.get("ETYMOLOGY_AI_BASE", "https://api.openai.com/v1").rstrip("/")
    model = os.environ.get("ETYMOLOGY_AI_MODEL", "gpt-4o-mini")
    prompt = f"""你是词源编辑。只能依据下面这段 Wiktionary 原文写中文说明，不得添加原文没有的信息，不得把假说写成定论。
单词：{word}
原文：
{source_text[:3000]}

请只输出一个 JSON 对象，不要代码块，字段：
{{"pos":"词性，如 n./v./adj.，未知留空",
 "gloss_zh":"简洁中文释义",
 "etymology_zh":"两到四句中文词源说明，保留原文中的语言阶段与形式",
 "morphemes":[{{"surface":"字母片段","id":"若能在给出的词素目录中匹配则填 id，否则 null"}}],
 "confidence":"high|medium|low",
 "note":"需要提醒的不确定之处"}}"""
    body = {
        "model": model,
        "messages": [
            {"role": "system", "content": "你是严谨的词源编辑，绝不编造。"},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0,
        "max_tokens": 900,
    }
    req = urllib.request.Request(
        base + "/chat/completions",
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=45) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        content = payload["choices"][0]["message"]["content"]
        m = re.search(r"\{.*\}", content, re.S)
        if not m:
            return None
        data = json.loads(m.group(0))
        data["_model"] = model
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def valid_morphemes(word: str, morphemes: list[dict], catalog: list[tuple[str, str, str]]) -> bool:
    if not morphemes:
        return False
    total = "".join(str(m.get("surface", "")) for m in morphemes)
    return total.lower() == word.lower()


# ---------------- 主流程 ----------------
def research_word(word: str, use_ai: bool = True, con: sqlite3.Connection | None = None) -> dict[str, Any]:
    word = normalize(word)
    if not word:
        raise ValueError("empty word")
    own = con is None
    if own:
        con = connect()
    try:
        existing = con.execute(
            "select word,pos,gloss_zh from words where word=?", (word,)
        ).fetchone()
        if existing:
            return {
                "word": word,
                "status": "in_db",
                "in_db": True,
                "pos": existing["pos"],
                "gloss_zh": existing["gloss_zh"],
            }

        catalog = load_catalog(con)
        fetched = fetch_etymology(word)
        text = fetched["text"]
        if not text:
            record = {
                "word": word,
                "status": "no_source",
                "source_site": WIKT,
                "source_page": fetched.get("page") or word,
                "source_url": "",
                "source_tier": "community",
                "source_label": "Wiktionary · 词源（未找到章节）",
                "etymology_en": "",
                "etymology_zh": "",
                "summary_zh": "",
                "gloss_zh": "",
                "pos": "",
                "morphemes": [],
                "root_id": None,
                "confidence": "low",
                "note": "Wiktionary 未提供该词的 Etymology 章节，未做任何推断。",
                "error": fetched.get("error", ""),
            }
            return record

        pieces, coverage = segment(word, catalog)
        root = pick_root(pieces)
        if not root:
            # 没有匹配到已知词根时，不做“硬拆”，避免把任意字母串说成词素
            pieces = []
        ai = ai_summary(word, text) if use_ai and ai_enabled() else None

        morphemes = pieces
        if ai and isinstance(ai.get("morphemes"), list) and valid_morphemes(word, ai["morphemes"], catalog):
            by_form = {f: (i, t) for f, i, t in catalog}
            ai_parts = []
            for m in ai["morphemes"]:
                surf = str(m.get("surface", ""))
                mid = m.get("id")
                if not mid:
                    cand = by_form.get(surf.lower())
                    mid = cand[0] if cand else None
                typ = by_form.get(surf.lower(), (None, "link"))[1] if surf.lower() in by_form else "link"
                ai_parts.append({"surface": surf, "id": mid, "type": typ})
            morphemes = ai_parts
            root = pick_root(morphemes) or root

        confidence = "low"
        if root and coverage >= 0.85:
            confidence = "high"
        elif root and coverage >= 0.65:
            confidence = "medium"
        if ai and ai.get("confidence") in ("high", "medium", "low"):
            confidence = ai["confidence"]

        record = {
            "word": word,
            "status": "draft",
            "in_db": False,
            "pos": (ai or {}).get("pos", "") or "",
            "gloss_zh": (ai or {}).get("gloss_zh", "") or "",
            "etymology_en": text[:2000],
            "etymology_zh": (ai or {}).get("etymology_zh", "") or "",
            "summary_zh": (ai or {}).get("summary_zh", "") or "",
            "source_site": WIKT,
            "source_page": fetched["page"],
            "source_url": fetched["url"],
            "source_tier": "community",
            "source_label": "Wiktionary · 英语词源",
            "morphemes": morphemes,
            "root_id": root,
            "confidence": confidence,
            "note": (ai or {}).get("note", "") or ("AI 已按原文总结" if ai else "未配置 AI，仅保存原文，待人工翻译与校订。"),
            "ai": ai,
        }
        return record
    finally:
        if own:
            con.close()


def save_research(record: dict[str, Any], con: sqlite3.Connection | None = None) -> int:
    own = con is None
    if own:
        con = connect()
    try:
        word = record["word"]
        old = con.execute("select id,status from research where word=?", (word,)).fetchone()
        status = record.get("status", "draft")
        if old and old["status"] == "published":
            status = "published"
        if old:
            con.execute(
                """
                UPDATE research SET pos=?, gloss_zh=?, etymology_en=?, etymology_zh=?, summary_zh=?,
                  source_site=?, source_page=?, source_url=?, source_tier=?, source_label=?,
                  morphemes_json=?, root_id=?, confidence=?, status=?, note=?, updated_at=?
                WHERE word=?
                """,
                (
                    record.get("pos", ""), record.get("gloss_zh", ""), record.get("etymology_en", ""),
                    record.get("etymology_zh", ""), record.get("summary_zh", ""),
                    record.get("source_site", ""), record.get("source_page", ""), record.get("source_url", ""),
                    record.get("source_tier", "community"), record.get("source_label", ""),
                    json.dumps(record.get("morphemes", []), ensure_ascii=False), record.get("root_id"),
                    record.get("confidence", ""), status, record.get("note", ""), now(), word,
                ),
            )
            rid = old["id"]
        else:
            cur = con.execute(
                """
                INSERT INTO research(word,pos,gloss_zh,etymology_en,etymology_zh,summary_zh,
                  source_site,source_page,source_url,source_tier,source_label,
                  morphemes_json,root_id,confidence,status,note,created_at,updated_at)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    word, record.get("pos", ""), record.get("gloss_zh", ""), record.get("etymology_en", ""),
                    record.get("etymology_zh", ""), record.get("summary_zh", ""),
                    record.get("source_site", ""), record.get("source_page", ""), record.get("source_url", ""),
                    record.get("source_tier", "community"), record.get("source_label", ""),
                    json.dumps(record.get("morphemes", []), ensure_ascii=False), record.get("root_id"),
                    record.get("confidence", ""), status, record.get("note", ""), now(), now(),
                ),
            )
            rid = cur.lastrowid
        con.commit()
        return rid
    finally:
        if own:
            con.close()


def research_and_save(word: str, use_ai: bool = True) -> dict[str, Any]:
    con = connect()
    try:
        rec = research_word(word, use_ai=use_ai, con=con)
        if not rec.get("in_db"):
            rec["id"] = save_research(rec, con=con)
        return rec
    finally:
        con.close()


# ---------------- 批量任务 ----------------
_jobs_lock = threading.Lock()
_jobs_running: set[str] = set()


def start_batch(job_id: str, words: list[str], use_ai: bool = True, save: bool = True) -> None:
    with _jobs_lock:
        if job_id in _jobs_running:
            return
        _jobs_running.add(job_id)
    t = threading.Thread(target=_run_batch, args=(job_id, words, use_ai, save), daemon=True)
    t.start()


def _run_batch(job_id: str, words: list[str], use_ai: bool, save: bool) -> None:
    con = connect()
    done = failed = 0
    try:
        for w in words:
            try:
                rec = research_word(w, use_ai=use_ai, con=con)
                if save and not rec.get("in_db"):
                    save_research(rec, con=con)
                done += 1
            except Exception:
                failed += 1
            con.execute(
                "UPDATE research_jobs SET done=?, failed=?, message=? WHERE id=?",
                (done, failed, w, job_id),
            )
            con.commit()
            time.sleep(1.2)
        con.execute(
            "UPDATE research_jobs SET status='done', finished_at=?, message=? WHERE id=?",
            (now(), f"完成 {done}，失败 {failed}", job_id),
        )
        con.commit()
    except Exception as e:
        con.execute(
            "UPDATE research_jobs SET status='error', message=?, finished_at=? WHERE id=?",
            (str(e)[:300], now(), job_id),
        )
        con.commit()
    finally:
        con.close()
        with _jobs_lock:
            _jobs_running.discard(job_id)


if __name__ == "__main__":
    for w in sys.argv[1:] or ["invisible"]:
        r = research_and_save(w)
        print(json.dumps(r, ensure_ascii=False, indent=2)[:1200])
