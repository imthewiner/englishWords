"""补齐 ECDICT 与有道都查不到的尾巴单词，并清洗本链条写过的弱释义。

用法：
  python scripts/derive_gloss.py            # 只报告
  python scripts/derive_gloss.py --apply    # 写回 words.gloss_zh
  python scripts/derive_gloss.py --tidy --apply   # 去 <主美>/[医]/残留词性前缀

背景：40,621 条单词经 ECDICT 回填 30,565 条、有道补抓 47 条后，仍剩 38 条——
英式拼写、WordNet 连字符复合词、罕见派生词，离线词库与有道都没有条目。
另有约 1,050 条释义只是「X 的变形」、181 条只是「<主英>= canonize」这类别名：
先由 fetch_gloss_online.py --weak 用有道改写，仍剩的在本脚本处理——
别名型换成目标词实义并标（同 xxx）；透明派生词按部件义拼；CURATED 里是逐条核定的定稿，
英文原义取自 en.wiktionary REST API / ECDICT definition，中文按本义写定，不编造义项。

落库记 admin_log（detail=derived:manual|derived:alias|derived:parts|tidy），可追溯依据。
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from backfill_gloss import ECDICT, POS_TOKEN, clean_translation, is_weak, load_ecdict, lookup  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(ROOT, "data", "db", "etymology.db")
REPORT = os.path.join(ROOT, "data", "reports", "gloss_derived.json")

# 部件义：ECDICT 查不到的后缀/组合成分在这里补齐，用于机器拼义
AFFIX_ZH = {
    "un": "不", "non": "非", "in": "不", "im": "不", "il": "不", "ir": "不",
    "dis": "不；去除", "de": "去除；向下", "re": "再；回", "pre": "前", "post": "后",
    "sub": "下；次", "super": "超；上", "semi": "半", "anti": "反；抗", "co": "共同",
    "con": "共同", "com": "共同", "inter": "之间", "trans": "跨越", "micro": "微",
    "macro": "宏；大", "mono": "单", "poly": "多", "auto": "自身；自动", "bio": "生物",
    "geo": "地", "tele": "远", "photo": "光", "hydro": "水", "aqua": "水", "acro": "末端",
    "zoo": "动物", "proto": "原始", "matri": "母", "idio": "自身", "cosmo": "宇宙",
    "thaumato": "奇迹", "like": "像……的", "less": "无……的", "ness": "……性；……状态",
    "ful": "充满……的", "er": "……者；……的人或物", "or": "……者", "ist": "……者",
    "ism": "……主义", "ish": "略带……的", "ous": "有……性质的", "ic": "……的",
    "al": "……的", "ive": "……的", "able": "可……的", "ly": "……地", "some": "……的",
    "eer": "……者", "wright": "……工匠", "latry": "崇拜", "phobic": "恐惧……的",
    "ise": "使……化", "ize": "使……化", "ing": "……的；……动作", "ed": "……的",
    "gibi": "吉比（2^30）", "mebi": "梅比（2^20）", "kibi": "基比（2^10）",
    "tebi": "太比（2^40）", "yobi": "尧比（2^80）", "bit": "位", "byte": "字节",
    "anaesthesia": "感觉缺失；麻醉", "mastigote": "鞭毛虫", "kin": "亲属",
}

# 逐条核定的定稿：英文义据 en.wiktionary / WordNet，中文按构词与本义写定
CURATED = {
    "serflike": "像农奴的（serf 农奴 + -like 像……的）",
    "cosmolatry": "对宇宙的崇拜（cosmo- 宇宙 + -latry 崇拜）",
    "acroanaesthesia": "肢端感觉缺失（acro- 末端 + anaesthesia 感觉缺失）",
    "semidark": "半暗的；微暗的（semi- 半 + dark 暗的）",
    "echolike": "像回声的（echo 回声 + -like 像……的）",
    "zoomastigote": "动物鞭毛虫（zoo- 动物 + mastigote 鞭毛虫）",
    "thaumatolatry": "对奇迹的崇拜（thaumato- 奇迹 + -latry 崇拜）",
    "niggardness": "吝啬；小气（niggard 吝啬鬼 + -ness 名词后缀）",
    "mettlesomeness": "有精神；勇猛（mettlesome 有精神的 + -ness 名词后缀）",
    "coconspire": "共同密谋（co- 共同 + conspire 密谋）",
    "demasculinise": "使失去男性特征；去男性化（de- 去除 + masculinise 使男性化）",
    "babelike": "像婴儿的（babe 婴儿 + -like 像……的）",
    "idiolatry": "自我崇拜（idio- 自身 + -latry 崇拜）",
    "matrikin": "母系亲属（matri- 母 + kin 亲属）",
    "colourise": "给……上色（colour 颜色 + -ise 使……；英式拼写）",
    "lordolatry": "崇拜权贵（lord 领主 + -latry 崇拜）",
    "subocean": "海面下的；海底的（sub- 下 + ocean 海洋）",
    "antitauon": "反τ子（anti- 反 + tauon τ子）",
    "gibibit": "吉比比特，2^30 位（gibi- 2^30 + bit 位）",
    "kibibit": "基比比特，2^10 位（kibi- 2^10 + bit 位）",
    "mebibit": "梅比比特，2^20 位（mebi- 2^20 + bit 位）",
    "protomammal": "原始哺乳动物（proto- 原始 + mammal 哺乳动物）",
    "yobibyte": "尧比字节，2^80 字节（yobi- 2^80 + byte 字节）",
    "pantomimer": "哑剧演员（pantomime 哑剧 + -er 人）",
    "bonyness": "骨瘦如柴；极度消瘦（bony 骨的 + -ness 名词后缀）",
    "czaristic": "沙皇的；沙皇专制的（czarist 沙皇的 + -ic ……的）",
    "caliche-topped": "顶部覆有钙积层的（caliche 钙积层 + topped 顶部有……的）",
    "he-huckleberry": "美洲山柳（Cyrilla racemiflora）；女贞叶山月桂（Lyonia ligustrina）",
    "wiry-stemmed": "茎细韧的（wiry 细韧的 + stemmed 有茎的）",
    "velvetweed": "天鹅绒草；短毛月见草（Oenothera curtiflora）",
    "stoneroot": "石根草（Collinsonia canadensis，薄荷科药用草本）",
    "freetail": "游离尾蝠（Tadarida brasiliensis，墨西哥游离尾蝠）",
    "billystick": "警棍（billy club）",
    "waggonwright": "制车匠（waggon 马车 + wright 工匠；同 wagonwright）",
    "chafeweed": "鼠曲草（Gnaphalium，旧时用于治擦伤）",
    "upstager": "抢戏者（upstage 抢戏 + -er 人）",
    "subvocalizer": "默读者；无声唇读者（subvocalize 默读 + -er 人）",
    "acapnotic": "不吸烟的人（a- 无 + 希腊语 kapnos 烟）",
    # 有道网络义给成了电视片名，按构词与本义改定
    "supertwister": "超强龙卷风（super- 超 + twister 龙卷风）",
}

# 第二批：有道与 ECDICT 都只给「X 的变形」的派生词，逐条按 en.wiktionary / WordNet 英文义核定
CURATED.update({
    "rollickingly": "欢闹地；无忧无虑地",
    "sacrificeable": "可牺牲的；可献祭的",
    "trepidly": "惊恐地；胆怯地",
    "scarecrowish": "像稻草人的；衣衫褴褛的",
    "stooper": "弯腰驼背者；屈从者",
    "bellicoseness": "好战；好斗",
    "mutableness": "易变性；无常",
    "archaicism": "古语；仿古（archaism 的异体）",
    "limnologically": "湖沼学上；从湖沼学角度",
    "frolicsomeness": "嬉戏；爱闹",
    "stoutheartedness": "刚毅；勇敢",
    "maltreater": "虐待者；滥用者",
    "domineeringness": "专横；盛气凌人",
    "symmetricalness": "对称性",
    "teemingness": "丰富；多产",
    "irresponsibleness": "不负责任",
    "conventionalisation": "惯例化；约定化（英式拼写）",
    "sociobiologically": "从社会生物学角度",
    "imminentness": "迫近；即将来临",
    "kinaesthetically": "动觉上；凭肌肉运动感觉",
    "amoristic": "恋爱的；爱情的",
    "impermeableness": "不可渗透性",
    "cannibalic": "食人的；野蛮残忍的",
    "heavenwardly": "朝向天空；朝向上帝",
    "distressfulness": "令人痛苦；悲惨",
    "brutalisation": "残暴化；使残忍（英式拼写）",
    "drawler": "拖长腔说话的人",
    "greenishness": "微绿；带绿",
    "songfulness": "宜于歌唱；旋律优美",
    "unfrozen": "解冻的；未冻结的",
    "uppishness": "傲慢；自命不凡",
    "voyeuristically": "以窥淫方式；偷窥地",
    "whiffer": "挥棒落空的击球手；吸入器",
    "bowdleriser": "删改者（删去不雅内容，英式拼写）",
    "anathematisation": "诅咒；革出教门（英式拼写）",
    "bistroic": "小酒馆的",
    "romanticistic": "浪漫主义的",
    "tansy-smelling": "有艾菊气味的",
    "niggler": "吹毛求疵者；闲混者",
    "curableness": "可治愈性",
    "madderwort": "染色茜草（Rubia tinctorum）；茜草科植物",
    "pineweed": "松叶金丝桃（Hypericum gentianoides）",
    "syllogizer": "用三段论推论者",
    "hospitableness": "好客；殷勤",
    "scourger": "鞭打者；惩罚者",
    "gourmandizer": "贪食者；美食家",
    "systemizer": "系统化者",
    "anaphasic": "细胞分裂后期的",
    "inadvisably": "不明智地；失策地",
    "cenobitical": "修道院的；住院修士的",
    "biotypic": "生物型的",
    "faddily": "挑剔地；追新求异",
    "racketiness": "喧闹；嘈杂",
    "biotitic": "黑云母的",
    "weepiness": "爱哭；伤感",
    "stalinize": "使斯大林化",
    "runtiness": "矮小；发育不良",
    "sarcosomal": "肌粒的",
    "peruked": "戴假发的",
    "cavitied": "有凹洞的；多孔的",
    "chromatographical": "色谱法的",
    "eupnoeic": "呼吸正常的",
    "mussiness": "凌乱；混乱",
    "coenobitical": "修道院的（同 cenobitical）",
    "albitic": "钠长石的",
    "allegoriser": "讽喻者；寓言作者",
    "backspacer": "退格键",
    "batholitic": "岩基的",
    "blastomeric": "裂球的",
    "hygrophytic": "喜湿的",
    "centrosomic": "中心体的",
    "coenobitic": "修道院的",
    "autotypic": "摹真本的；碳印法的",
    "poetizer": "作诗者；蹩脚诗人",
    "squattiness": "矮胖",
    "belemnitic": "箭石的",
    "bistred": "染成赭褐色的",
    "nubbiness": "结节；粗糙",
    "shelver": "上架者；书架管理员",
    "moonily": "梦幻般地；恍惚地",
    "gimpiness": "跛；瘸",
    "blastospheric": "囊胚的",
    "just-opened": "刚打开的",
})

# 已有释义但明确不对，必须覆盖
FORCE = {"supertwister"}

ALIAS = re.compile(r"[=＝]\s*([A-Za-z][A-Za-z' -]{1,30}?)\s*$")


def resolve_alias(con: sqlite3.Connection, gloss: str, rows: dict, lemmas: dict) -> str:
    """把「<主英>= canonize」这类纯别名释义，换成别名词的实义，并标明同义关系。"""
    m = ALIAS.search(gloss)
    if not m:
        return ""
    target = m.group(1).strip().lower()
    if not target:
        return ""
    hit = con.execute("select word, gloss_zh from words where lower(word) = ?", (target,)).fetchone()
    if hit and not is_weak(hit["gloss_zh"]):
        cleaned = clean_translation(hit["gloss_zh"])
        if cleaned and not is_weak(cleaned):
            return f"{cleaned}（同 {target}）"
    key, _mode = lookup(target, rows, lemmas)
    if key:
        text = clean_translation(rows[key]["translation"])
        if text and not is_weak(text):
            return f"{text}（同 {target}）"
    return ""


def part_gloss(surface: str, entry_zh: str, rows: dict, lemmas: dict) -> str:
    if entry_zh and entry_zh.strip():
        return entry_zh.strip().split("；")[0][:12]
    key, _mode = lookup(surface.strip("-"), rows, lemmas)
    if key:
        text = clean_translation(rows[key]["translation"])
        if text:
            return text.split("；")[0][:12]
    bare = surface.strip("-").lower()
    for affix, zh in AFFIX_ZH.items():
        if bare == affix:
            return zh
    return ""


def compose_parts(con: sqlite3.Connection, word_id: int, rows: dict, lemmas: dict) -> str:
    parts = con.execute(
        """
        select p.surface, e.meaning_zh from word_parts p
        left join entries e on e.id = p.morpheme_id
        where p.word_id = ? order by p.seq
        """,
        (word_id,),
    ).fetchall()
    pieces = []
    for surface, meaning in parts:
        gloss = part_gloss(surface, meaning or "", rows, lemmas)
        pieces.append(f"{surface} {gloss}".strip() if gloss else surface.strip())
    if not pieces:
        return ""
    return "（构词：" + " + ".join(pieces) + "）"


def tidy(con: sqlite3.Connection, apply: bool) -> None:
    """统一清洗本脚本链条写过的释义：去 <主美>/[医] 这类标注与残留词性前缀。"""
    logged = {r[0] for r in con.execute(
        "select distinct target from admin_log where action='gloss_backfill'")}
    updates: list[tuple[str, int]] = []
    for row in con.execute("select id, word, gloss_zh from words order by id"):
        if str(row["id"]) not in logged:
            continue
        gloss = row["gloss_zh"] or ""
        if not re.search(r"<[^>]{1,10}>", gloss) and not POS_TOKEN.match(gloss):
            continue
        cleaned = clean_translation(gloss)
        if cleaned and cleaned != gloss and not is_weak(cleaned):
            updates.append((cleaned, row["id"]))
    print(f"待清洗 {len(updates):,} 条")
    for gloss, wid in updates[:15]:
        word = con.execute("select word from words where id=?", (wid,)).fetchone()[0]
        print(f"  {word:<18} → {gloss}")
    if apply and updates:
        now = time.strftime("%Y-%m-%dT%H:%M:%S")
        con.executemany("update words set gloss_zh=?, updated_at=? where id=?",
                        [(g, now, w) for g, w in updates])
        con.executemany(
            "insert into admin_log(action, target, detail, created_at) values('gloss_backfill', ?, 'tidy', ?)",
            [(str(w), now) for _g, w in updates])
        con.commit()
        print(f"已清洗 {len(updates):,} 条")
    elif not apply:
        print("这是 dry-run；确认后加 --apply 写回。")


def main() -> None:
    apply = "--apply" in sys.argv
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    if "--tidy" in sys.argv:
        tidy(con, apply)
        con.close()
        return
    pool = con.execute("select id, word, gloss_zh from words order by id").fetchall()
    targets = [r for r in pool if is_weak(r["gloss_zh"])]
    print(f"缺释义或弱释义 {len(targets):,} 条（其中为空 {sum(1 for r in targets if not (r['gloss_zh'] or '').strip()):,}）")

    rows, lemmas = load_ecdict(ECDICT) if os.path.exists(ECDICT) else ({}, {})
    updates: list[tuple[str, int, str]] = []
    unresolved: list[str] = []
    for row in targets:
        word = row["word"]
        curated = CURATED.get(word)
        if curated:
            updates.append((curated, row["id"], "derived:manual"))
            continue
        alias = resolve_alias(con, row["gloss_zh"] or "", rows, lemmas)
        if alias:
            updates.append((alias, row["id"], "derived:alias"))
            continue
        if re.search(r"[=＝]", row["gloss_zh"] or ""):
            unresolved.append(word)
            continue
        tail = compose_parts(con, row["id"], rows, lemmas)
        if tail:
            updates.append((f"{word}{tail}", row["id"], "derived:parts"))
        else:
            unresolved.append(word)

    # 已有释义但明确有误的，强制覆盖
    for word in FORCE:
        hit = con.execute("select id, gloss_zh from words where word = ?", (word,)).fetchone()
        if hit and (hit["gloss_zh"] or "") != CURATED[word] and word in CURATED:
            updates.append((CURATED[word], hit["id"], "derived:manual"))

    print(f"可补 {len(updates):,} 条，仍无解 {len(unresolved):,} 条")
    for gloss, wid, mode in updates[:100]:
        word = con.execute("select word from words where id = ?", (wid,)).fetchone()["word"]
        print(f"  {word:<20} [{mode}] {gloss}")
    if unresolved:
        print("仍无解:", " ".join(unresolved[:60]))

    report = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "targets": len(targets),
        "filled": len(updates),
        "unresolved": unresolved,
        "basis": "en.wiktionary REST definitions + 构词部件义",
        "items": [{"word": con.execute("select word from words where id=?", (w,)).fetchone()[0],
                   "gloss": g, "mode": m} for g, w, m in updates],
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
    con.executemany(
        "update words set gloss_zh=?, updated_at=? where id=?",
        [(gloss, now, wid) for gloss, wid, _mode in updates],
    )
    con.executemany(
        "insert into admin_log(action, target, detail, created_at) values('gloss_backfill', ?, ?, ?)",
        [(str(wid), mode, now) for _gloss, wid, mode in updates],
    )
    con.commit()
    left = con.execute(
        "select count(*) from words where gloss_zh is null or trim(gloss_zh) = ''"
    ).fetchone()[0]
    con.close()
    print(f"已写回 {len(updates):,} 条，剩余无释义 {left:,} 条")


if __name__ == "__main__":
    main()
