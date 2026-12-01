# DXK-74 I 阶段报告：structure_fail 与 no_morpheme 两池

## 结论

- `words` **18,385 / 68,251 = 26.94%**（本轮 11,766 → 18,385，+6,619）
- `entries` 12,456（697 前缀 / 11,229 根 / 504 后缀 + 26 字母）；`word_parts` 39,056 行
- 缺切分 0、空 `morphemes_json` 0、拼接全等 100%
- `no_morpheme` **7,380 → 102**；`structure_fail` 3,294 → 3,956


## 复核回滚：kaikki compound 名单

- 名单：`etymology_templates` name∈{compound,com}，master 内 4,237 词
- 已发布命中：英语 compound 模板 **423（2.25%）** + 拉丁/希腊词源层复合 15 = **438（2.33%）**
- 首轮撤 430 条，复核发现 404 条是早期已发布（越界），已恢复 403；另恢复 20 条词缀型；净回滚 6 条纯自由词复合，留 draft
- `words` 18,815 → **18,808**；`note=compound_not_root_family` 只留 6 条
- 无模板且严格双自由词：1,040 → 严格口径 319（316 在历史侧、本轮 3）；只出清单，未自动撤

## 任务 1：structure_fail 3,294 逐项定位（入池时，DXK-73 口径）

| 门项 | 词数 | 5 条例子 | 处置 |
|---|---:|---|---|
| 复合型（政策：不进 words） | 2,626 | `acrylamide`, `admass`, `afterworld`, `airbrake`, `airburst` | 不动：自由词复合不进词族 |
| 整词祖先门 | 481 | `abnormality`, `abnormally`, `acceptant`, `acceptation`, `accepted` | **口径修正后放行并发布**（compose 证据下该门不适用） |
| 无 root | 160 | `ableism`, `acetate`, `acetic`, `afoot`, `akinesia` | 107 条最长构件是 master 整词 → 建同形 root；53 条前缀+后缀无实词基，保留 |
| 锚定门 | 12 | `ago`, `amiss`, `doable`, `doer`, `forgo` | compose 证据下放行并发布 |
| 位置冲突（首段是后缀） | 8 | `asshole`, `mealtime`, `moreover`, `sometime`, `stockfish` | 自由词复合，保留 |
| 位置冲突（末段是前缀） | 7 | `doorstep`, `hereof`, `holdall`, `nearby`, `nowhere` | 自由词复合，保留 |

说明：整词祖先门原判 `abnormally → abnormal + ly` 为「整词祖先」，但原文写的就是构词式，属把证据当反证（DXK-69 结论）。修正后该批切分优先递归展开已发布整词基：`abnormally → ab|norm|al|ly`、`adduction → ad|duct|ion`。

当前 `structure_fail` 剩余：

| 门项 | 词数 | 示例 |
|---|---:|---|
| 复合型（政策：不进 words） | 3,274 | `aboveground`, `acrylamide`, `addlebrained`, `addlehead`, `addlepated` |
| 无 root | 247 | `acapnotic`, `acetate`, `acetic`, `acromicria`, `adipose` |
| 位置与词素类型冲突（末段是前缀） | 13 | `acetaminophen`, `coeliac`, `elsewhere`, `hereof`, `holdall` |
| 位置与词素类型冲突（首段是后缀） | 5 | `asshole`, `colewort`, `ignescent`, `linseed`, `moreover` |
| 锚定门 | 1 | `hemianopia` |

## 任务 2：no_morpheme 7,380 原文再挖掘

口径：从 `etymology_en` 抽「`X + Y`」构词式与连字符词素，逐段与 `entries` 比对；缺的按位置建条，`extra_json.provenance=text_expression`，允许 df=1；专名构件（`Mac- + Adam`）与单字母部件不建条。

- 拟建部件 5,963 条，实际新增 5,962 条（{'root': 5606, 'suffix': 114, 'prefix': 242}）
- 发布后剩余 88 条（复核回滚后复跑 102 条），按不可分解打标（不改 status）：

| 类别 | 词数 | 含义 |
|---|---:|---|
| `proper_name_base` | 67 | 专名/人名地名作构件 |
| `hyphen_compound` | 17 | 连字符复合词基 |
| `undecomposable` | 4 | 残片/单字母，无可用词基 |

**整词外来词检查**：剩余 88 条里 0 条符合「整词借入」（`kimono`/`dachshund` 这类在 `dp_only`，本就不在 no_morpheme 池，按边界未动）。

## 20 条跨字母段抽检（本轮 text_expression 发布）

| 词 | 部件 | 证据 |
|---|---|---|
| `abasement` | a + base + ment | text_expression（原文构词式全等） |
| `baboonish` | baboon + ish | text_expression（原文构词式全等） |
| `cackle` | cack + le | text_expression（原文构词式全等） |
| `daftly` | daft + ly | text_expression（原文构词式全等） |
| `earldom` | earl + dom | text_expression（原文构词式全等） |
| `fabulously` | fabulous + ly | text_expression（原文构词式全等） |
| `gainfully` | gain + ful + ly | text_expression（原文构词式全等） |
| `habitually` | habit + ual + ly | text_expression（原文构词式全等） |
| `iconic` | icon + ic | text_expression（原文构词式全等） |
| `jabberer` | jabber + er | text_expression（原文构词式全等） |
| `keratoconjunctivitis` | kerato + conjunctivitis | text_expression（原文构词式全等） |
| `laborious` | labor + ious | text_expression（原文构词式全等） |
| `machinelike` | machine + like | text_expression（原文构词式全等） |
| `nacreous` | nacre + ous | text_expression（原文构词式全等） |
| `oafish` | oaf + ish | text_expression（原文构词式全等） |
| `pacifistic` | pacifist + ic | text_expression（原文构词式全等） |
| `quadrillionth` | quadr + illion + th | text_expression（原文构词式全等） |
| `rabbinic` | rabbi + n + ic | text_expression（原文构词式全等） |
| `sacredly` | sacred + ly | text_expression（原文构词式全等） |
| `tabernacle` | taberna + cle | text_expression（原文构词式全等） |

## 未收录原因（复跑 `scripts/uncaptured_report.py`）

| 原因 | 词数 |
|---|---:|
| `no_etymology` | 14,704 |
| `etymology_junk` | 3,358 |
| `no_morpheme` | 102 |
| `structure_fail` | 3,956 |
| `dp_only` | 27,745 |
| 可发未发 | 1 |

## 边界与复跑

- 未动 seed（284 条）与已发布旧词；复合型（`_work/tpl_compound.jsonl` + 自由词复合）不进 `words`。
- 脚本：`pool_digest.py`（度量）→ `fill_text_parts.py`（补条）→ `publish_text_parts.py`（发布）→ `tag_undecomposable.py`（残池打标）→ `uncaptured_report.py`（复归因）。
- 回归：`test_segmentation` 10/10、`test_ancestor_guard` 6/6、`test_anchor_gate` 7/7、`test_etymon_precision` 7/7、`validate_parts` 0 缺失。
