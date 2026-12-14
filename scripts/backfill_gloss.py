"""用 ECDICT 离线词库为缺释义的单词回填 words.gloss_zh（幂等）。

用法：
  python scripts/backfill_gloss.py             # 只报告能补多少、抽样 20 条
  python scripts/backfill_gloss.py --apply     # 写回数据库
  python scripts/backfill_gloss.py --download  # 词库缺失时先下载（约 66MB，走环境代理）

背景：words 里 40,621 条有 30,650 条 gloss_zh 为空。释义只由 seed / ciba（词霸天下）
两条线写入，之后的 auto_approve、compound_*、form_of_publish、surface_analysis、
supplement_etymology_template 六条线按模板/切分/词源发布，全程没有查过词典，
发布门也只校验切分与证据，从未要求 gloss，于是越扩越空。

数据源：ECDICT（https://github.com/skywind3000/ECDICT，MIT），单文件 CSV，
770,611 条，含中文 translation、英文 definition、词形 exchange。
先按原词直查，再试连字符/空格归一，最后用 exchange 的 0:lemma 反查屈折形。

落库只改 gloss_zh 为空的行，不覆盖既有释义；来源记入 admin_log，
报告写入 data/reports/gloss_backfill.json（含仍未命中的单词，交给在线补抓）。
"""
from __future__ import annotations

import csv
import json
import os
import re
import sqlite3
import sys
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(ROOT, "data", "db", "etymology.db")
ECDICT = os.path.join(ROOT, "data", "sources", "ecdict.csv")
REPORT = os.path.join(ROOT, "data", "reports", "gloss_backfill.json")
ECDICT_URL = "https://raw.githubusercontent.com/skywind3000/ECDICT/master/ecdict.csv"

POS_TOKEN = re.compile(
    r"^(?:interj|abbr|pref|suf|comb|phr|adj|adv|prep|conj|pron|aux|art|num|"
    r"vt|vi|pl|n|v|a|ad)[.．]\s*",
    re.I,
)
DOMAIN_TAG = re.compile(r"^(?:\[[^\]]{1,10}\]|<[^>]{1,10}>)\s*")
MAX_LEN = 60


def clean_translation(raw: str) -> str:
    """把 ECDICT 的多行中文稿件压成一行短释义：去领域标签、去词性前缀、义项去重。"""
    raw = (raw or "").replace("\\n", "\n")
    senses: list[str] = []
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        while DOMAIN_TAG.match(line):
            line = DOMAIN_TAG.sub("", line).strip()
        # ECDICT 有 "vi.,vt. ..." / "a. ,n. ..." 这种连写词性，要反复剥到正文
        while True:
            m = POS_TOKEN.match(line)
            if m:
                line = line[m.end():].strip()
                continue
            trimmed = line.lstrip(" .。;；,，")
            if trimmed != line:
                line = trimmed
                continue
            break
        line = line.strip(" .。;；,，")
        if line and line not in senses:
            senses.append(line)
        if len(senses) >= 3:
            break
    if not senses:
        return ""
    text = "；".join(senses)
    # 有道/ECDICT 常见「词条：整句解释」写法，卡片只留词条义，解释留给在线词典
    if "：" in text:
        head = text.split("：", 1)[0].strip()
        if len(head) >= 3:
            text = head
    text = text.replace(", ", "、")
    text = re.sub(r'(?<=[\u4e00-\u9fff）)”"]),', "、", text)
    if len(text) > MAX_LEN:
        text = text[: MAX_LEN - 1].rstrip("；，, ") + "…"
    return text


WEAK_PATTERN = re.compile(
    r"的(变体|变形|异体|变体形式)$|的过去式$|的过去分词$|的复数$|的第三人称单数$"
    r"|的现在分词$|的比较级$|的最高级$|^[=＝]"
)
ALIAS_RX = re.compile(r"[=＝]\s*[A-Za-z][A-Za-z' -]*[A-Za-z]")
BRACKETS_RX = re.compile(r"<[^>]{0,12}>|\[[^\]]{0,12}\]")


def is_weak(gloss: str) -> bool:
    """释义是否不可用：空、无中文、只是「X 的变体/过去式」交叉引用、或只有英文别名。"""
    text = (gloss or "").strip()
    if not text:
        return True
    if not re.search(r"[\u4e00-\u9fff]", text):
        return True
    if WEAK_PATTERN.search(text):
        return True
    # 「<主英>= canonize」「[主英国英语] = etherize」：去掉别名与标注后没有中文义项
    core = BRACKETS_RX.sub("", ALIAS_RX.sub("", text))
    return not re.search(r"[\u4e00-\u9fff]", core)


def word_variants(word: str) -> list[str]:
    w = word.strip().lower()
    out = [w]
    for cand in (w.replace("-", " "), w.replace("-", ""), w.replace(" ", ""),
                 w.replace("'", ""), w.replace("’", "")):
        if cand and cand not in out:
            out.append(cand)
    return out


def load_ecdict(path: str) -> tuple[dict[str, dict], dict[str, str]]:
    """返回 (词条表, 屈折形→原形)。键均为小写。"""
    csv.field_size_limit(10**7)
    rows: dict[str, dict] = {}
    lemmas: dict[str, str] = {}
    with open(path, encoding="utf-8", newline="") as f:
        for rec in csv.DictReader(f):
            key = (rec.get("word") or "").strip().lower()
            if not key:
                continue
            rows[key] = rec
            for part in (rec.get("exchange") or "").split("/"):
                if part.startswith("0:"):
                    lemma = part[2:].strip().lower()
                    if lemma and lemma not in lemmas:
                        lemmas[lemma] = key
    return rows, lemmas


def lookup(word: str, rows: dict[str, dict], lemmas: dict[str, str]) -> tuple[str, str]:
    """返回 (命中的键, 命中方式)，未命中返回 ("", "")。"""
    for cand in word_variants(word):
        rec = rows.get(cand)
        if rec and (rec.get("translation") or "").strip():
            return cand, "direct"
    for cand in word_variants(word):
        lemma = lemmas.get(cand)
        if lemma:
            rec = rows.get(lemma)
            if rec and (rec.get("translation") or "").strip():
                return lemma, "lemma"
    return "", ""


def download(path: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    print(f"下载 ECDICT → {path}")
    tmp = path + ".part"
    req = urllib.request.Request(ECDICT_URL, headers={"User-Agent": "englishWords/backfill"})
    with urllib.request.urlopen(req, timeout=300) as resp, open(tmp, "wb") as out:
        while True:
            chunk = resp.read(1 << 20)
            if not chunk:
                break
            out.write(chunk)
    os.replace(tmp, path)
    print(f"完成，{os.path.getsize(path)} 字节")


def main() -> None:
    apply = "--apply" in sys.argv
    reclean = "--reclean" in sys.argv
    if "--download" in sys.argv and not os.path.exists(ECDICT):
        download(ECDICT)
    if not os.path.exists(ECDICT):
        print(f"缺少词库 {ECDICT}，先跑：python scripts/backfill_gloss.py --download")
        sys.exit(1)

    t0 = time.time()
    rows, lemmas = load_ecdict(ECDICT)
    print(f"ECDICT {len(rows):,} 条，屈折索引 {len(lemmas):,} 条，载入 {time.time() - t0:.1f}s")

    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    if reclean:
        # 只重算「最终来源仍是 ecdict」的行：admin_log 里该词最后一条 gloss_backfill 记录是 ecdict
        # （之后被 youdao / derived 改写过的不能覆盖，否则会把在线修正冲回 ECDICT 原文）
        latest: dict[str, str] = {}
        for target, detail in con.execute(
            "select target, detail from admin_log where action = 'gloss_backfill' order by id"
        ):
            latest[target] = detail or ""
        ids = [int(t) for t, d in latest.items() if d.startswith("ecdict:") and t.isdigit()]
        targets = []
        for i in range(0, len(ids), 900):
            chunk = ids[i:i + 900]
            marks = ",".join("?" * len(chunk))
            targets.extend(con.execute(
                f"select id, word from words where id in ({marks}) order by id", chunk).fetchall())
        print(f"重算本脚本回填的释义 {len(targets):,} 条")
    else:
        targets = con.execute(
            "select id, word from words where gloss_zh is null or trim(gloss_zh) = '' order by id"
        ).fetchall()
        print(f"缺释义单词 {len(targets):,} 条")

    updates: list[tuple[str, int, str]] = []
    unmatched: list[str] = []
    samples: list[dict] = []
    by_mode = {"direct": 0, "lemma": 0}
    for row in targets:
        key, mode = lookup(row["word"], rows, lemmas)
        if not key:
            unmatched.append(row["word"])
            continue
        gloss = clean_translation(rows[key]["translation"])
        if not gloss:
            unmatched.append(row["word"])
            continue
        by_mode[mode] += 1
        updates.append((gloss, row["id"], f"ecdict:{mode}:{key}"))
        if len(samples) < 20:
            samples.append({"word": row["word"], "matched": key, "mode": mode, "gloss": gloss})

    print(f"命中 {len(updates):,} 条（直查 {by_mode['direct']:,}，屈折回查 {by_mode['lemma']:,}），"
          f"未命中 {len(unmatched):,} 条")
    for s in samples:
        print(f"  {s['word']:<18} → {s['gloss']}")

    report = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "source": "ECDICT stardict.csv (MIT)",
        "source_url": ECDICT_URL,
        "targets": len(targets),
        "reclean": reclean,
        "matched": len(updates),
        "matched_direct": by_mode["direct"],
        "matched_lemma": by_mode["lemma"],
        "unmatched": len(unmatched),
        "unmatched_words": unmatched,
        "samples": samples,
        "applied": apply,
    }
    os.makedirs(os.path.dirname(REPORT), exist_ok=True)
    with open(REPORT, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    if not apply:
        con.close()
        print(f"这是 dry-run；报告已写入 {os.path.relpath(REPORT, ROOT)}，确认后加 --apply 写回。")
        return

    now = time.strftime("%Y-%m-%dT%H:%M:%S")
    if reclean:
        con.executemany(
            "update words set gloss_zh=?, updated_at=? where id=?",
            [(gloss, now, wid) for gloss, wid, _src in updates],
        )
    else:
        con.executemany(
            "update words set gloss_zh=?, updated_at=? where id=? and (gloss_zh is null or trim(gloss_zh)='')",
            [(gloss, now, wid) for gloss, wid, _src in updates],
        )
    if not reclean:
        con.executemany(
            "insert into admin_log(action, target, detail, created_at) values('gloss_backfill', ?, ?, ?)",
            [(str(wid), src, now) for _gloss, wid, src in updates],
        )
    con.commit()
    left = con.execute(
        "select count(*) from words where gloss_zh is null or trim(gloss_zh) = ''"
    ).fetchone()[0]
    con.close()
    print(f"已写回 {len(updates):,} 条，剩余无释义 {left:,} 条")


if __name__ == "__main__":
    main()
