"""
Wikipedia / Wiktionary 抓取与解析工具（仅依赖标准库）。

用途：为词源知识库采集可引用的原文证据。
- 依据 MediaWiki action=parse 接口取得渲染后的 HTML
- 按语言章节 / Etymology 小节抽取纯文本
- 结果缓存到 _work/cache，避免重复请求
"""

from __future__ import annotations

import gzip
import hashlib
import html as htmllib
import io
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request

WORK_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "_work")
CACHE_DIR = os.path.join(WORK_DIR, "cache")
UA = "EtymologyKB/1.0 (educational research; contact: local)"


def _cache_path(site: str, page: str) -> str:
    key = hashlib.sha1(f"{site}|{page}".encode("utf-8")).hexdigest()[:16]
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", page)[:60]
    return os.path.join(CACHE_DIR, f"{site}_{safe}_{key}.json")


def _http_get(url: str, retries: int = 5) -> bytes:
    delay = 2.0
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Encoding": "gzip"})
            with urllib.request.urlopen(req, timeout=40) as resp:
                raw = resp.read()
                if resp.headers.get("Content-Encoding") == "gzip":
                    raw = gzip.decompress(raw)
                return raw
        except urllib.error.HTTPError as e:
            if e.code in (429, 503) and attempt < retries - 1:
                time.sleep(delay)
                delay *= 2
                continue
            raise
        except Exception:
            if attempt < retries - 1:
                time.sleep(delay)
                delay *= 2
                continue
            raise
    raise RuntimeError("unreachable")


def fetch_parse(site: str, page: str, refresh: bool = False) -> dict:
    """site 形如 en.wiktionary.org / en.wikipedia.org"""
    os.makedirs(CACHE_DIR, exist_ok=True)
    path = _cache_path(site, page)
    if os.path.exists(path) and not refresh:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    url = (
        f"https://{site}/w/api.php?action=parse&page={urllib.parse.quote(page)}"
        "&prop=text&format=json&formatversion=2&redirects=1&disableeditsection=1"
    )
    raw = _http_get(url)
    data = json.loads(raw.decode("utf-8"))
    if "parse" not in data:
        raise RuntimeError(f"no parse for {page}: {str(data)[:200]}")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    time.sleep(1.5)
    return data


TAG_RE = re.compile(r"<[^>]+>")
DROP_RE = re.compile(
    r"<(sup|style|script)[^>]*>.*?</\1>|"
    r'<span class="mw-editsection".*?</span></div>|'
    r'<span class="mw-editsection-bracket">.*?</span>',
    re.S,
)


def strip_tags(fragment: str) -> str:
    s = DROP_RE.sub(" ", fragment)
    s = re.sub(r"<br\s*/?>", " ", s)
    s = re.sub(r"</(p|li|div|dd|dt|h\d)>", " \n", s)
    s = TAG_RE.sub("", s)
    s = htmllib.unescape(s)
    s = s.replace("\u200b", "").replace("\xa0", " ")
    s = re.sub(r"[ \t]+", " ", s)
    s = re.sub(r"\n\s*\n+", "\n", s)
    return s.strip()


HEAD_RE = re.compile(
    r'<div class="mw-heading mw-heading(?P<lvl>[234])"[^>]*>\s*<h(?P=lvl)[^>]*id="(?P<id>[^"]+)"[^>]*>(?P<title>.*?)</h(?P=lvl)>',
    re.S,
)


def split_sections(html: str) -> list[dict]:
    """把渲染 HTML 切分为若干小节：level / id / title / body。"""
    heads = list(HEAD_RE.finditer(html))
    out = []
    for i, m in enumerate(heads):
        start = m.end()
        end = heads[i + 1].start() if i + 1 < len(heads) else len(html)
        out.append(
            {
                "level": int(m.group("lvl")),
                "id": m.group("id"),
                "title": strip_tags(m.group("title")),
                "body": html[start:end],
            }
        )
    return out


def language_section(secs: list[dict], lang: str) -> list[dict]:
    """返回某个语言（h2）下的全部小节（含语言本身）。"""
    inside = False
    depth_lang = None
    picked = []
    for s in secs:
        if s["level"] == 2:
            inside = s["id"] == lang or s["title"] == lang
            depth_lang = s if inside else None
            if inside:
                picked.append(s)
            continue
        if inside:
            picked.append(s)
    return picked


def etymology_text(secs_lang: list[dict], which: int = 1) -> str | None:
    hits = []
    for s in secs_lang:
        if s["level"] in (3, 4) and s["title"].startswith("Etymology"):
            text = strip_tags(s["body"])
            text = re.sub(r"^\s*\[edit\]\s*", "", text)
            hits.append(text)
    if not hits:
        return None
    idx = min(max(which - 1, 0), len(hits) - 1)
    return hits[idx]


def get_etymology(site: str, page: str, lang: str | None, refresh: bool = False, which: int = 1) -> dict:
    data = fetch_parse(site, page, refresh=refresh)
    html = data["parse"]["text"]
    secs = split_sections(html)
    if lang is None:
        text = etymology_text(secs, which)
    else:
        text = etymology_text(language_section(secs, lang), which)
    return {
        "site": site,
        "page": page,
        "lang": lang,
        "url": f"https://{site}/wiki/{urllib.parse.quote(page.replace(' ', '_'))}",
        "text": text,
    }


def section_by_title(secs: list[dict], title: str, level: int = 2) -> str | None:
    """按标题取小节正文（用于 Wikipedia 的 History 等章节）。"""
    for i, s in enumerate(secs):
        if s["level"] == level and s["title"] == title:
            body = [strip_tags(s["body"])]
            for nxt in secs[i + 1:]:
                if nxt["level"] <= level:
                    break
                body.append(strip_tags(nxt["body"]))
            return "\n".join(x for x in body if x)
    return None


def first_sentences(text: str, max_chars: int = 480) -> str:
    """截取词源段落开头的完整句子，作为引用证据。"""
    text = re.sub(r"\s+", " ", text).strip()
    parts = re.split(r"(?<=[.;])\s+(?=[A-Z“(])", text)
    out = ""
    for p in parts:
        if len(out) + len(p) > max_chars and out:
            break
        out = (out + " " + p).strip()
        if len(out) > max_chars * 0.6:
            break
    return out or text[:max_chars]


if __name__ == "__main__":
    for site, page, lang in [
        ("en.wiktionary.org", "fero", "Latin"),
        ("en.wiktionary.org", "A", "Translingual"),
        ("en.wikipedia.org", "A", None),
    ]:
        r = get_etymology(site, page, lang)
        print("=" * 20, page, lang)
        print((r["text"] or "<none>")[:600].replace("\n", " "))
