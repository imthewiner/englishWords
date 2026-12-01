"""生成带版本、带许可的目标词表 data/wordlists/master.txt。

标准依据：docs/AI-词源扩充标准.md 第 7.1 节——「所有英语单词」必须先落成
一个有版本、有出处的目标词表，没有目标词表不得声称已覆盖。

数据源：Princeton WordNet 3.0（词元 lemma 全集）
  - 版本：3.0（2006，WordNet 3.0 database）
  - 许可：WordNet License（可自由使用/修改/分发，需保留版权声明）
  - 下载：https://wordnetcode.princeton.edu/3.0/WNdb-3.0.tar.gz

过滤规则（对齐标准第 6 节第一步）：
  - 只保留 `[a-z][a-z'\\-]{0,40}`：小写、无空格、无专有名词（大写开头直接丢弃）；
  - 丢弃多词短语（WordNet 用 `_` 连接，如 `New_York`）；
  - 丢弃纯数字、纯符号、含重音符号的条目；
  - 去重后按字母序排列。

用法：
  python scripts/build_wordlist.py                # 用缓存，没有则下载
  python scripts/build_wordlist.py --force        # 强制重新下载
  python scripts/build_wordlist.py --out data/wordlists/master.txt
"""
from __future__ import annotations

import argparse
import gzip
import json
import os
import re
import sys
import tarfile
import urllib.request
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE_DIR = os.path.join(ROOT, "_work", "wordnet")
ARCHIVE = os.path.join(CACHE_DIR, "WNdb-3.0.tar.gz")
DICT_DIR = os.path.join(CACHE_DIR, "dict")

SOURCE_URL = "https://wordnetcode.princeton.edu/3.0/WNdb-3.0.tar.gz"
SOURCE_NAME = "Princeton WordNet"
SOURCE_VERSION = "3.0"
SOURCE_LICENSE = "WordNet License (Princeton University)"
SOURCE_LICENSE_URL = "https://wordnet.princeton.edu/license-and-commercial-use"
DATA_FILES = ("data.noun", "data.verb", "data.adj", "data.adv")
WORD_RE = re.compile(r"[a-z][a-z'\-]{0,40}")


def download(force: bool = False) -> None:
    os.makedirs(CACHE_DIR, exist_ok=True)
    if os.path.exists(ARCHIVE) and not force:
        return
    print(f"downloading {SOURCE_URL}", file=sys.stderr)
    req = urllib.request.Request(SOURCE_URL, headers={"User-Agent": "EtymologyKB/1.0"})
    with urllib.request.urlopen(req, timeout=180) as resp:
        data = resp.read()
    with open(ARCHIVE, "wb") as f:
        f.write(data)
    print(f"saved {len(data)} bytes -> {ARCHIVE}", file=sys.stderr)


def extract(force: bool = False) -> str:
    """解包 WNdb-3.0.tar.gz，返回 dict 目录。"""
    download(force=force)
    marker = os.path.join(DICT_DIR, "data.noun")
    if os.path.exists(marker) and not force:
        return DICT_DIR
    os.makedirs(DICT_DIR, exist_ok=True)
    with tarfile.open(ARCHIVE, "r:gz") as tar:
        tar.extractall(CACHE_DIR)
    if not os.path.exists(marker):
        nested = os.path.join(CACHE_DIR, "dict", "dict")
        if os.path.exists(os.path.join(nested, "data.noun")):
            return nested
        raise SystemExit(f"unexpected archive layout under {CACHE_DIR}")
    return DICT_DIR


def parse_lemmas(dict_dir: str) -> set[str]:
    """从 WordNet data.* 里取全部 lemma。"""
    words: set[str] = set()
    for name in DATA_FILES:
        path = os.path.join(dict_dir, name)
        if not os.path.exists(path):
            continue
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                if not line or line.startswith("  "):
                    continue
                # 格式：synset_offset lex_filenum ss_type w_cnt word lex_id [word lex_id ...] | gloss
                head, _, _gloss = line.partition("|")
                parts = head.split()
                if len(parts) < 5:
                    continue
                try:
                    w_cnt = int(parts[3], 16)
                except ValueError:
                    continue
                idx = 4
                for _ in range(w_cnt):
                    if idx >= len(parts):
                        break
                    lemma = parts[idx]
                    idx += 2  # 跳过 lex_id
                    words.add(lemma)
    return words


def keep(word: str) -> bool:
    if "_" in word:          # 多词短语
        return False
    if not word.isascii():
        return False
    if not WORD_RE.fullmatch(word):  # 含大写=专有名词；含数字/重音符号一律丢弃
        return False
    return True


def build(out_path: str, force: bool = False) -> dict:
    dict_dir = extract(force=force)
    lemmas = parse_lemmas(dict_dir)
    kept = sorted({w for w in lemmas if keep(w)})
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(kept) + "\n")
    meta = {
        "list_name": SOURCE_NAME,
        "list_version": SOURCE_VERSION,
        "license": SOURCE_LICENSE,
        "license_url": SOURCE_LICENSE_URL,
        "source_url": SOURCE_URL,
        "retrieved_at": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        "raw_lemmas": len(lemmas),
        "total_words": len(kept),
        "filter": "lowercase ASCII only, ^[a-z][a-z'\\-]{0,40}$, no multiword phrases, no proper nouns",
        "file": os.path.relpath(out_path, ROOT).replace("\\", "/"),
        "generated_by": "scripts/build_wordlist.py",
    }
    meta_path = os.path.splitext(out_path)[0] + ".meta.json"
    with open(meta_path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)
        f.write("\n")
    return meta


def main() -> int:
    p = argparse.ArgumentParser(description="生成 data/wordlists/master.txt")
    p.add_argument("--out", default=os.path.join(ROOT, "data", "wordlists", "master.txt"))
    p.add_argument("--force", action="store_true", help="强制重新下载并解包")
    args = p.parse_args()
    meta = build(args.out, force=args.force)
    print(json.dumps(meta, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
