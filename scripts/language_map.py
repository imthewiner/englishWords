"""语言标签中英映射：entries.language 存中文，etymology_en 是英文，两侧要对得上。

用法：
  from language_map import to_en, to_zh, canonical
  to_en("拉丁语")            -> "Latin"
  to_en("拉丁语／日耳曼语")   -> "Latin / Germanic"
  canonical("Latin")         -> "Latin"
"""
from __future__ import annotations

ZH2EN = {
    "拉丁语": "Latin",
    "中世纪拉丁语": "Medieval Latin",
    "晚期拉丁语": "Late Latin",
    "通俗拉丁语": "Vulgar Latin",
    "古拉丁语": "Old Latin",
    "古希腊语": "Ancient Greek",
    "希腊语": "Greek",
    "拜占庭希腊语": "Byzantine Greek",
    "英语": "English",
    "古英语": "Old English",
    "中古英语": "Middle English",
    "现代英语": "Modern English",
    "法语": "French",
    "古法语": "Old French",
    "中古法语": "Middle French",
    "诺曼法语": "Anglo-Norman",
    "德语": "German",
    "古高地德语": "Old High German",
    "中古高地德语": "Middle High German",
    "低地德语": "Low German",
    "荷兰语": "Dutch",
    "中古荷兰语": "Middle Dutch",
    "古诺斯语": "Old Norse",
    "丹麦语": "Danish",
    "瑞典语": "Swedish",
    "冰岛语": "Icelandic",
    "意大利语": "Italian",
    "西班牙语": "Spanish",
    "葡萄牙语": "Portuguese",
    "加泰罗尼亚语": "Catalan",
    "罗马尼亚语": "Romanian",
    "爱尔兰语": "Irish",
    "古爱尔兰语": "Old Irish",
    "威尔士语": "Welsh",
    "阿拉伯语": "Arabic",
    "波斯语": "Persian",
    "希伯来语": "Hebrew",
    "土耳其语": "Turkish",
    "梵语": "Sanskrit",
    "印地语": "Hindi",
    "俄语": "Russian",
    "波兰语": "Polish",
    "捷克语": "Czech",
    "乌克兰语": "Ukrainian",
    "匈牙利语": "Hungarian",
    "芬兰语": "Finnish",
    "爱沙尼亚语": "Estonian",
    "南非荷兰语": "Afrikaans",
    "马来语": "Malay",
    "汉语": "Chinese",
    "日语": "Japanese",
    "原始印欧语": "Proto-Indo-European",
    "原始日耳曼语": "Proto-Germanic",
    "原始西日耳曼语": "Proto-West Germanic",
    "原始意大利语": "Proto-Italic",
    "原始希腊语": "Proto-Hellenic",
    "原始斯拉夫语": "Proto-Slavic",
    "原始凯尔特语": "Proto-Celtic",
    "日耳曼语": "Germanic",
    "斯拉夫语": "Slavic",
    "凯尔特语": "Celtic",
    "字母": "Letter",
    "符号": "Symbol",
}

EN_SET = {v.lower() for v in ZH2EN.values()}


def _split(value: str) -> list[str]:
    for sep in ("／", "/", "|", "、", ","):
        if sep in value:
            return [x.strip() for x in value.split(sep) if x.strip()]
    return [value.strip()] if value.strip() else []


def to_en(value: str) -> str:
    """中文标签 → 英文；已是英文的原样返回；复合标签按分隔符逐段映射。"""
    parts = _split(value or "")
    out = []
    for p in parts:
        if p in ZH2EN:
            out.append(ZH2EN[p])
        elif p.lower() in EN_SET:
            out.append(next(v for v in ZH2EN.values() if v.lower() == p.lower()))
        else:
            out.append(p)
    return " / ".join(out)


def to_zh(value: str) -> str:
    rev = {v.lower(): k for k, v in ZH2EN.items()}
    parts = _split(value or "")
    return " / ".join(rev.get(p.lower(), p) for p in parts)


def canonical(value: str) -> str:
    """归一成英文标签，供与 etymology_en 比对。"""
    return to_en(value)


if __name__ == "__main__":
    for s in ("拉丁语", "古希腊语", "拉丁语／日耳曼语", "Middle English", "字母"):
        print(s, "->", to_en(s))
