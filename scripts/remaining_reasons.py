# -*- coding: utf-8 -*-
"""逐条归因：未收录 35,240 条到底卡在哪一步。只读，产出 data/reports/remaining_reasons.json。"""
import collections, io, json, os, re, sqlite3, sys, time
sys.path.insert(0, 'scripts')
import blocked_after_f as B
import dp_estimate
import gap_unlock
import research

ROOT = os.path.abspath('.')
DB = os.path.join(ROOT, 'data', 'db', 'etymology.db')
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
t0 = time.time()

con = sqlite3.connect(DB); con.row_factory = sqlite3.Row
ent = B.Entries(con)
words = {str(r[0]).lower() for r in con.execute('select word from words')}
etym = {str(r[0]).lower(): (r[1] or '') for r in con.execute('select word, etymology_en from research')}
catalog = research.load_catalog(con)
con.close()
trie = dp_estimate.build_trie(catalog)

master = B.load_master()
tpl_affix = B.load_jsonl_parts(B.TPL_AFFIX)
tpl_compound = B.load_jsonl_parts(B.TPL_COMPOUND)
compounds = set(tpl_compound)
_cp = os.path.join(ROOT, '_work', 'compound_words.json')
if os.path.exists(_cp):
    _cw = json.load(open(_cp, encoding='utf-8')).get('words') or {}
    compounds |= {w for w, info in _cw.items() if 'en' in (info.get('langs') or [])}
affix = B.load_affix_index()
forms_all = set(ent.form_cands)
_wl = {}
_wlp = os.path.join(ROOT, '_work', 'affix_whitelist.json')
if os.path.exists(_wlp):
    _wl = json.load(open(_wlp, encoding='utf-8')).get('counts') or {}
_PURE = set(_wl.get('prefix') or {}) | set(_wl.get('suffix') or {})

LANG_TAGS = re.compile(
    r"\b(?:English|Latin|French|Greek|German|Dutch|Italian|Spanish|Portuguese|"
    r"Old English|Middle English|Old French|Middle French|Old Norse|Sanskrit|Arabic|"
    r"Hebrew|Ancient Greek|Anglo-Norman|Old High German|Modern English|Danish|Swedish|"
    r"Icelandic|Catalan|Romanian|Irish|Welsh|Persian|Turkish|Russian|Polish|Czech|"
    r"Ukrainian|Hungarian|Finnish|Estonian|Afrikaans|Malay|Chinese|Japanese|"
    r"Proto-[A-Z][A-Za-z-]+)\b"
)
PUNCT = re.compile(r"[.,;:!?]")


def is_junk(text: str) -> bool:
    head = (text or '')[:140]
    if head.lstrip().lower().startswith('etymology tree'):
        return True
    return not PUNCT.search(head) and len(LANG_TAGS.findall(head)) >= 3


def tpl_params_of(w):
    out = set()
    for row in affix.get(w, []):
        out.update(row.get('params') or [])
    return out


reason = collections.Counter()
sub = collections.defaultdict(collections.Counter)
examples = collections.defaultdict(list)
residue_top = collections.Counter()

def ex(key, w, limit=6):
    if len(examples[key]) < limit:
        examples[key].append(w)

cand = sorted(master - words)
for w in cand:
    txt = etym.get(w, '')
    if not txt.strip():
        reason['A 无词源原文'] += 1
        # 形态细分
        if '-' in w: kind = '连字符词'
        elif w.isupper(): kind = '全大写'
        elif re.search(r'(ed|ing|s|es|er|est)$', w): kind = '屈折形后缀'
        elif len(w) <= 3: kind = '≤3 字母'
        else: kind = '其他'
        sub['A 无词源原文'][kind] += 1
        ex('A 无词源原文/' + kind, w)
        continue

    tpl = tpl_affix.get(w)
    comp = gap_unlock.compose_parts(txt, w)
    if tpl or comp:
        parts = tpl or comp
        if tpl:
            if ''.join(parts) != w:
                reason['D 结构门'] += 1; sub['D 结构门']['模板拼接不全等'] += 1; continue
            pieces = B.seg_pieces(ent, w, parts, 'template')
            miss = [p['surface'] for p in pieces if not p.get('id')]
            if miss:
                reason['E 缺词素'] += 1; sub['E 缺词素']['模板'] += 1; continue
        else:
            miss = [p for p in parts if p not in forms_all]
            if miss:
                reason['E 缺词素'] += 1; sub['E 缺词素']['构词式'] += 1; continue
            pieces = B.seg_pieces(ent, w, parts, 'compose')
        if w in compounds:
            reason['D 结构门'] += 1; sub['D 结构门']['复合词但无自由词证据'] += 1; continue
        if sum(1 for p in pieces if p.get('type') == 'root'
               and str(p.get('surface', '')) in master
               and str(p.get('surface', '')) not in _PURE) >= 2:
            reason['D 结构门'] += 1; sub['D 结构门']['两自由词复合'] += 1; continue
        gate = B.gate_split(ent, w, pieces, txt, tpl_params_of(w), w in compounds,
                            compose_evidence=not tpl)
        if gate is None:
            reason['F 可发未发'] += 1
        else:
            reason['D 结构门'] += 1
            sub['D 结构门'][B.gate_key(gate) if hasattr(B, 'gate_key') else gate.split('：')[0]] += 1
        continue

    if is_junk(txt):
        reason['B 原文是词源树碎片'] += 1
        continue

    reason['C 只有 DP，无构词式'] += 1
    dp_pieces, _cov = dp_estimate.segment_fast(w, trie)
    zero = bool(dp_pieces) and all(p.get('id') for p in dp_pieces)
    if not dp_pieces:
        sub['C 只有 DP，无构词式']['DP 切不出'] += 1
        continue
    if not zero:
        res = ''.join(p['surface'] for p in dp_pieces if not p.get('id'))
        residue_top[res[:20]] += 1
        sub['C 只有 DP，无构词式']['DP 有残留'] += 1
        ex('C/残留', w)
        continue
    root = research.pick_root(dp_pieces)
    if not root:
        sub['C 只有 DP，无构词式']['零残留但无 root'] += 1
        continue
    pieces = [{'surface': p['surface'], 'id': p['id'], 'type': p['type']} for p in dp_pieces]
    gate = B.gate_split(ent, w, pieces, txt, tpl_params_of(w), False)
    if gate is None:
        sub['C 只有 DP，无构词式']['零残留且结构全过（只差证据）'] += 1
        ex('C/零残留过门', w)
    else:
        key = gate.split('：')[0]
        sub['C 只有 DP，无构词式']['零残留但 ' + key] += 1
        ex('C/' + key, w)

out = {
    'generated_at': time.strftime('%Y-%m-%d %H:%M:%S'),
    'words': len(words), 'candidates': len(cand),
    'top': dict(reason.most_common()),
    'sub': {k: dict(v.most_common()) for k, v in sub.items()},
    'examples': {k: v for k, v in examples.items()},
    'residue_top': dict(residue_top.most_common(40)),
    'elapsed_sec': round(time.time() - t0, 1),
}
os.makedirs('data/reports', exist_ok=True)
json.dump(out, io.open('data/reports/remaining_reasons.json', 'w', encoding='utf-8', newline='\n'),
          ensure_ascii=False, indent=2)
print(json.dumps({k: out[k] for k in ('words', 'candidates', 'top')}, ensure_ascii=False, indent=1))
for k, v in out['sub'].items():
    print(k, json.dumps(v, ensure_ascii=False))
print('residue top', json.dumps(out['residue_top'], ensure_ascii=False)[:400])
print('sec', out['elapsed_sec'])
