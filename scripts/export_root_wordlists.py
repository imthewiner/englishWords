"""按词霸天下的词根目录，为每个词根导出一份「英文 / 中文意思」两列 xlsx。

数据源：data/db/etymology.db
  book_sections.root_entry_id -> 词根
  book_words.word / gloss_zh  -> 该词根下的单词与释义
输出：CorrectionBook/.../standard/E/词根英语/2027版/{词根名}_2027_0.1.xlsx

用法：
  python scripts/export_root_wordlists.py --dry-run     # 只打印统计
  python scripts/export_root_wordlists.py               # 全量导出
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / 'data' / 'db' / 'etymology.db'
OUT_DIR = Path(
    r'D:\000data\002amdyData\000gitData\CorrectionBook\server\uploads\standard\E\词根英语\2027版'
)
YEAR = '2027'

INVALID_SHEET = re.compile(r'[\[\]\:\*\?/\\]')

# 词霸原书这 4 条只有词形没有中文（memory 记档的已知瑕疵），按构词成分补译并单列进报告。
GLOSS_OVERRIDES = {
    'transformed': 'v. 转变；改造（transform 的过去式、过去分词）',
    'trophy-class': 'adj. 奖杯级的；顶级的',
    'oxygen-carrying': 'adj. 携氧的；运氧的',
    'point-of-use': 'adj. 使用地点的；即取即用的',
}


def sheet_title(name: str) -> str:
    title = INVALID_SHEET.sub('_', name).strip() or 'root'
    return title[:31]


def root_name(form: str, display: str) -> str:
    """词根名：form 本身干净就用 form，否则（如 di.root、scape.root2）取 display 去掉连字符。"""
    if re.fullmatch(r'[A-Za-z0-9]+', form or ''):
        return form
    cleaned = re.sub(r'[^A-Za-z0-9]', '', display or '')
    return cleaned or re.sub(r'[^A-Za-z0-9]', '', form or '')


def load_roots(conn: sqlite3.Connection) -> list[tuple[str, int]]:
    rows = conn.execute(
        """
        SELECT e.form, e.display, bs.root_entry_id
        FROM book_sections bs JOIN entries e ON e.id = bs.root_entry_id
        GROUP BY bs.root_entry_id
        ORDER BY e.form COLLATE NOCASE
        """
    ).fetchall()
    return [(root_name(form, display), rid) for form, display, rid in rows]


def load_words(conn: sqlite3.Connection, root_id: int) -> list[tuple[str, str]]:
    rows = conn.execute(
        """
        SELECT bw.word, bw.gloss_zh
        FROM book_words bw JOIN book_sections bs ON bs.id = bw.section_id
        WHERE bs.root_entry_id = ?
        ORDER BY bw.book_id, bs.no, bw.ord
        """,
        (root_id,),
    ).fetchall()

    seen: dict[str, tuple[str, str]] = {}
    for word, gloss in rows:
        key = word.strip().lower()
        if not key:
            continue
        gloss = (gloss or '').strip()
        if key in seen:
            # 同一词的后续条目只在已有释义为空时补位
            if not seen[key][1] and gloss:
                seen[key] = (seen[key][0], gloss)
            continue
        seen[key] = (word.strip(), gloss)

    # 书内释义缺失时回退到 words 表
    missing = [k for k, v in seen.items() if not v[1]]
    for key in missing:
        row = conn.execute(
            'SELECT gloss_zh FROM words WHERE lower(word) = ? ORDER BY id LIMIT 1', (key,)
        ).fetchone()
        if row and (row[0] or '').strip():
            word, _ = seen[key]
            seen[key] = (word, row[0].strip())

    # 仍缺者用补译表兜底
    for key, (word, gloss) in list(seen.items()):
        if not gloss and key in GLOSS_OVERRIDES:
            seen[key] = (word, GLOSS_OVERRIDES[key])

    return sorted(seen.values(), key=lambda item: item[0].lower())


def write_book(path: Path, title: str, words: list[tuple[str, str]]) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = title
    font = Font(name='Calibri', size=12)
    for row_idx, (word, gloss) in enumerate(words, start=1):
        c1 = ws.cell(row_idx, 1, word)
        c2 = ws.cell(row_idx, 2, gloss)
        c1.font = font
        c2.font = font
    wb.save(path)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--out', type=Path, default=OUT_DIR)
    args = parser.parse_args()

    conn = sqlite3.connect(DB)
    roots = load_roots(conn)
    total = 0
    empty = []
    plan = []
    for form, rid in roots:
        words = load_words(conn, rid)
        plan.append((form, words))
        total += len(words)
        if not words:
            empty.append(form)

    print(f'roots={len(roots)} words_total={total} empty_roots={len(empty)}')
    if args.dry_run:
        for form, words in plan:
            print(f'{form:<12} {len(words):>4}')
        return

    args.out.mkdir(parents=True, exist_ok=True)
    written = 0
    report = []
    for form, words in plan:
        if not words:
            continue
        path = args.out / f'{form}_{YEAR}_0.1.xlsx'
        write_book(path, sheet_title(form), words)
        written += 1
        report.append({
            'root': form,
            'file': path.name,
            'words': len(words),
            'supplemented': [w for w, g in words if w.lower() in GLOSS_OVERRIDES and g == GLOSS_OVERRIDES.get(w.lower())],
        })

    report_path = ROOT / '_work' / 'root_wordlists_report.json'
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(f'written={written} dir={args.out} report={report_path}')


if __name__ == '__main__':
    main()
