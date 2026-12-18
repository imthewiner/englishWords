# 词源图谱 · Etymologion

一个可交互的英语词源知识库：**从 26 个字母，到词根，再到单词**。
每条词源都附有抓取留存的外文原文、来源站点与可核对链接；中文叙述只转述这些原文，不自行编造。

- 规模：26 个字母 · 14,680 个词根 · 1,401 个前缀 · 604 个后缀 · 40,621 个单词 · 68,251 条探源记录（57,778 条有词源文本：55,188 原文 + 2,590 推定）· 210 条原文依据
- 覆盖：WordNet 3.0 词表 68,251 词中 **40,621 词已切分入词族（54.9%）**，其余作词源探源展示（未收录原因见 [data/reports/uncaptured.md](data/reports/uncaptured.md)）
- 关系图谱：词素 ↔ 单词的力导向关系图，可悬停看字源、点击看关联，并直接增删改节点与关系（`#/graph/`）
- 数据：SQLite 数据库 + Markdown 文档（同一份数据的两套交付）
- 前端：原生 HTML/CSS/JS，无构建步骤，桌面与手机自适应
- 后端：FastAPI，前台只读、后台可写，前后端通过 JSON API 完全分离
- 后台：`/admin/` 统一管理信息源、探源草稿、批量任务与操作日志
- 扩展：`scripts/etymology_cli.py` + `etymology-research` Skill，可按标准查词源、批量扩充
- AI 操作规范：[docs/AI-词源扩充标准.md](docs/AI-词源扩充标准.md)

---

## 一、启动

```powershell
# 在项目根目录
python -m uvicorn backend.app:app --port 8000 --host 127.0.0.1
```

- 前台：<http://127.0.0.1:8000/>
- 后台：<http://127.0.0.1:8000/admin/>
- API 文档：<http://127.0.0.1:8000/api/docs>

也可以运行 `run.ps1` 一键启动并打开浏览器。

桌面快捷方式：双击桌面上的「englishWords 词源库」即可启动；它指向 `run.ps1`，会先检测 8000 端口，服务就绪后再打开浏览器。换机后可右键 `run.ps1` 创建快捷方式。

后台默认只监听 127.0.0.1，不强制登录。若需要额外保护，启动前设置令牌：

```powershell
$env:ADMIN_TOKEN = "your-token"
```

之后后台右上角「⚿」填入同一令牌，所有 `/api/admin/*` 请求会带 `X-Admin-Token`。

---

## 二、目录结构

```
englishWords/
├─ backend/
│  ├─ app.py              # 公开 API + 静态托管 + 探源入口
│  ├─ graph_api.py        # 关系图谱：子图 / 节点档案 / 搜索 + 进程内缓存
│  ├─ admin_api.py        # 后台 API：信息源/条目/探源/任务/日志 + 图谱增删改
│  ├─ store.py            # DB 连接、来源链接与序列化工具
│  └─ requirements.txt
├─ frontend/
│  ├─ index.html          # 前台
│  ├─ book/
│  │  ├─ index.html       # 词霸天下语料页（浏览 / 背诵 / 默写）
│  │  ├─ book.css
│  │  └─ book.js
│  ├─ admin/
│  │  ├─ index.html       # 后台（独立页面，同一套视觉）
│  │  └─ assets/          # admin.css / admin.js
│  └─ assets/
│     ├─ css/style.css    # 前台样式
│     ├─ css/graph.css    # 关系图谱样式
│     ├─ js/api.js        # 前台 API 客户端
│     ├─ js/graph.js      # 关系图谱：Canvas 力导向 + 检视器 + 增删改
│     └─ js/app.js        # 前台 hash 路由
├─ data/
│  ├─ seed/               # 人工撰写的种子（字母/词根/词缀/单词）
│  ├─ db/etymology.db     # SQLite
│  ├─ book/ciba/          # 词霸天下语料：md/ 原文、json/ 结构化、manifest.json
│  └─ md/                 # Markdown：索引、字母、词根、词缀、信息源总表、探源草稿
├─ scripts/
│  ├─ wiki.py             # Wiktionary 抓取 / 章节解析 / 缓存 / 限速
│  ├─ fetch_*.py          # 原始证据采集
│  ├─ build_db.py         # 从种子重建库与文档（带切分强校验）
│  ├─ db_schema.py        # 后台扩展表结构（幂等迁移）
│  ├─ migrate_admin.py    # 迁移脚本
│  ├─ research.py         # 探源服务：抓原文 → 切分 → 可选 AI 总结 → 写草稿
│  ├─ etymology_cli.py    # CLI：lookup / expand / batch / roots / sources
│  ├─ export_md.py        # 从数据库导出 Markdown（含后台修改）
│  ├─ build_affix_whitelist.py  # 从 kaikki 抽词缀证据 → _work/affix_whitelist.json
│  ├─ reclassify_affixes.py     # 按白名单纠正误定型词缀（可 dry-run）
│  ├─ build_polyvalent_roots.py # 同形词缀/词根建关联（两栖词形）
│  ├─ publish_templates.py      # 按词缀型模板补词素并发布
│  ├─ publish_etym_compose.py   # 按「词源构词式全等」发布（原文 A + B 与切分逐段一致）
│  ├─ blocked_breakdown.py      # 模板词挡下原因分桶
│  ├─ uncaptured_report.py      # 未收录原因五类分类报告（→ data/reports/）
│  ├─ verify_export.py          # 全量导出 + 计数核对 + 20 条切分抽检
│  ├─ dp_sim.py                 # DP 切分模拟（--db 可指向旧库对比）
│  ├─ validate_parts.py         # word_parts 与 entries 的角色一致性校验
│  ├─ diff_word_parts.py        # 两版库逐行比 word_parts / words
│  ├─ clean_evidence.py   # 清理 Wiktionary 导航碎片
│  ├─ ciba_book.py        # 词霸天下 PDF → MD/JSON → books/book_sections/book_words
│  ├─ test_graph_api.py   # 关系图谱只读冒烟测试（不写库）
│  ├─ repair_family_counts.py  # 重算 family_count（默认 dry-run，--apply 写回）
│  └─ check_db.py         # 统计核查
├─ skills/etymology-research/SKILL.md
├─ docs/AI-词源扩充标准.md
├─ _work/                 # 原始证据缓存
└─ run.ps1 / run_backend.ps1 / run_frontend.ps1
```

---

## 三、不编造原则

流程固定为 **先取原文 → 再写中文 → 建库 → 页面**，顺序不颠倒。

1. **取原文**
   - 字母：Wiktionary 字母条目的 Translingual 词源，参照 Wikipedia 字母史；
   - 词根：对应拉丁/希腊词条的 Etymology；
   - 词缀：对应词缀条目的 Etymology。
   抓取限速并有 429/SSL 退避，原文缓存于 `_work/`，避免二次转述失真。

2. **来源分级**
   - `official`：官方或授权词典；
   - `academic`：学术出版物；
   - `community`：Wiktionary / Wikipedia，**非官方**；
   - `web`：一般网络来源，**未核实**。

   当前 152 条 seed 证据全部为 `community`。前台证据卡与后台列表都会显示「非官方 · 社区编纂」，并给出原始页面链接。若后台新增未核实链接，标 `web`，同样显式提示。

3. **写中文**
   只做两件事：把原文说清楚，把演变链排清楚；原文没说清的不补，原文是假说的标明假说。
   11 个词根（`tract`、`form`、`man`、`soph`、`phil`、`geo`、`chron`、`morph`、`micro`、`mono`、`pan`）标为「词源存疑」。

4. **切分强校验**
   所有单词的「前缀 / 词根 / 后缀 / 连接成分」拼接必须与拼写完全一致，否则构建退出。
   这是词根金色高亮、逐段点击展开的前提。

> 数据边界：只收有原文可查证的词源，不处理民间词源。**「收录所有单词」指每个词都有归属，不等于每个词都能分解**：68,251 词里约七成不是词根词缀结构，只能作词源探源展示，不进词族（详见 [data/reports/uncaptured.md](data/reports/uncaptured.md)）。

---

## 四、前台功能

| 入口 | 内容 |
|---|---|
| 首页字母墙 | 26 个字母，进入字母档案：起源、含义、演变链、原文、相关词根与单词 |
| 词根馆 | 14,680 个词根，拉丁/希腊筛选、按词根或释义搜索 |
| 词缀廊 | 1,401 前缀 + 604 后缀，进入同缀词族 |
| 词根/词缀详情 | 中文起源 + 演变链 + 原文依据（带来源性质徽章与链接）+ 同族词（当前词素金色高亮）+ 共现词素 |
| 单词详情 | 前缀 / 词根 / 后缀 / 连接成分分成分支，每段可点回词素页；同族词中共享词素高亮 |
| 关系图谱 `/graph/` | 词素 ↔ 单词的力导向关系图：悬停看字源卡，单击看关联，双击展开，并可增删改节点与关系 |
| 库外单词 | 自动显示网络探源结果：英文原文、来源链接、切分、可信度；标注「非官方 · 待校订」 |
| 未探源单词 | 提供「开始探源」按钮，后台抓取后轮询显示，不生成无依据内容 |
| 搜索 | 顶栏实时检索词素与单词，回车跳第一条 |
| 词霸天下 `/book/` | 六册 PDF 语料：按书 → 词根节 → 词条浏览，词根在单词中的位置高亮，可整节默写 |

前台为 hash 路由：`#/letter/B`、`#/root/fer`、`#/affix/trans`、`#/word/transfer`、`#/graph/entry/fer`。

### 关系图谱（`#/graph/`）

入口有三处：顶栏「关系图谱」、每个词素页与单词页的「在关系图谱中查看」、直接访问 `#/graph/entry/fer` 或 `#/graph/word/transfer`。不带参数时以词根 `fer` 开场。

**交互**

| 动作 | 效果 |
|---|---|
| 悬停节点 | 浮出字源卡：类型、释义（中/英）、语言、词源形式、词族规模、演变链、词源正文摘录；单词节点显示构词切分与各段含义 |
| 单击节点 | 右侧检视器展开完整档案：字源正文、演变链、原文依据、相关单词、共现词素、人工关系；画布同步淡化无关节点，只留一阶邻居 |
| 双击节点 | 把它的一阶关系并进画布（逐层扩展），已存在的节点不重复铺开 |
| 拖动 / 滚轮 | 拖动节点钉住位置，拖动空白平移，滚轮以光标为中心缩放；手机支持双指缩放 |
| 搜索框 | 按词素或单词检索，回车设为焦点（同名时单词优先于同名词素） |
| 词数上限 | 26 / 48 / 80，控制以词素为中心时铺开的单词数量，兼顾可读性与性能 |
| 画布右上 ＋ / － / 全屏 | 放大、缩小；最下方的全屏按钮把画布与右侧检视器一起铺满屏幕（原生全屏，不支持时降级到顶部图层），再点一次或按 Esc 退出 |

**关系从哪来、能不能改**

| 连线 | 数据来源 | 可否直接编辑 |
|---|---|---|
| 构词 `part`（单词用了哪些词素） | `word_parts` 切分记录 | 只读；在单词的「编辑释义 / 切分」里调整 |
| 变体 `variant` | `entries.extra_json.variants` | 编辑词素的「变体」字段 |
| 共现 `partner`（常一起构词） | 同词共现统计（`family_count ≤ 800` 才计算） | 只读 |
| 同族 `sibling`（共享词素的单词） | 切分交集 | 只读 |
| 人工关系（同源 / 派生 / 变体 / 对照 / 相关 / 自定义） | 新表 `graph_edges` | 可增、可改标签与备注、可删 |

**增删改查**

- 新增词素：画布右上「＋ 词素」，写 form、释义、语言、词源形式、变体与词源正文；ID 默认取 form。
- 新增单词：「＋ 单词」，给出词性与释义，切分片段可逐段绑定库内词素；保存前必须满足「片段拼接 === 单词」。
- 编辑：词素改释义 / 词源正文 / 变体等；单词改词性、释义、核心词根与切分（切分即构词关系的增删方式）。
- 删除：单词连同切分一起删；词素被引用时会二次确认，`force=1` 连带删除使用它的单词并重算相关词族计数。
- 全部写操作落 `data/db/etymology.db`，并写入 `admin_log`（`entry.create/update/delete`、`word.*`、`graph.edge.*`）。
- 若启动时设置了 `ADMIN_TOKEN`，图谱会弹窗要求填令牌，令牌只存本机 `localStorage`。

**接口**

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/graph/subgraph?kind=entry|word|auto&id=…` | 以某节点为中心的一阶子图；`word_limit` / `partner_limit` / `sibling_limit` 控制铺开量 |
| GET | `/api/graph/node/{kind}/{id}` | 节点完整档案（全文词源、原文依据、词霸天下节次、人工关系） |
| GET | `/api/graph/search?q=…` | 图谱搜索：词素前缀 + 释义/词源形式补全，单词前缀 |
| GET | `/api/graph/stats` | 各类型数量、人工关系数、关系类型表 |
| POST / PATCH / DELETE | `/api/admin/entries…` | 词素增改删（DELETE 支持 `force=1`） |
| POST / PATCH / PUT / DELETE | `/api/admin/words…` | 单词增改删；`PUT /words/{id}/parts` 重写切分 |
| POST / PATCH / DELETE | `/api/admin/graph/edges…` | 人工关系的增改删 |

**性能与边界**

- 单次子图硬上限 320 个节点；以词素为中心时，每个单词最多再带 3 个实义部件，避免 df=1 的噪声切分铺满画布。
- 只读接口带进程内 180 秒缓存，任何写操作自增版本号并清空缓存。
- 本机实测：子图首屏 60–600 ms（受磁盘页缓存影响），命中缓存 5–10 ms，30 KB 左右载荷。
- 目前 16,711 个词素中只有 251 条有词源正文（129 条有演变链）。没有正文的节点不生成内容，明确显示「该词素只收录了构词信息」，人工补写也只在编辑后才显示。

---

## 五、后台功能（`/admin/`）

侧栏六个模块：

1. **概览**：词素、单词、信息源、草稿数量；来源性质分布；最近任务与操作。
2. **词源条目**：按类型/状态/关键词筛选；抽屉内编辑中文含义、词源说明、发布状态、学界存疑标记；可跳前台核对。
3. **信息源**：统一列出原文、站点、页面、性质、状态、链接；新增/编辑/删除；支持按性质与状态筛选。
4. **探源记录**：查看抓取原文、机器切分与可信度；校订中文、词性、释义、核心词根；发布、退回、重新探源。
5. **AI 拓展**：单单词探源；单词表批量探源（最多 200，1.2 秒间隔）；任务队列进度。
6. **操作日志**：条目修改、来源增删、发布、任务等全部留痕。

发布规则：只有当词素切分能完整还原单词、且核心词根存在于词库时，才写入 `words` / `word_parts` 并进入词族；否则仅作为网络探源公开显示。

---

## 六、AI 探源

`scripts/research.py` 的标准流程：

1. 规范化单词 → 查正式词库；已有则直接返回，不重复抓取。
2. 抓 Wiktionary 英语 Etymology 章节（原词 / 小写；失败再试自动语言）。
3. 清理 `Etymology tree` 导航碎片，只保留成句原文。
4. 用库内词根/前缀/后缀做**受限最长匹配**（前缀只在词首、后缀只在词尾、词根至少 3 字母）；无词根则不硬拆。
5. 可选调用 OpenAI 兼容接口生成中文，prompt 明确「只能依据原文，不得补写」。
6. 写入 `research` 草稿，附来源、链接、切分、confidence、备注。

配置 AI（可选）：

```powershell
$env:ETYMOLOGY_AI_BASE  = "https://api.openai.com/v1"
$env:ETYMOLOGY_AI_KEY   = "sk-..."
$env:ETYMOLOGY_AI_MODEL = "gpt-4o-mini"
```

**未配置时只保存英文原文，中文留空并标「待校订」**，不会用模型记忆补写词源。

批量任务由后台线程逐个处理并更新 `research_jobs`；管理页轮询进度。

---

## 七、CLI 与 Skill

CLI 位于 `scripts/etymology_cli.py`，所有命令在项目根运行：

```powershell
python scripts/etymology_cli.py status
python scripts/etymology_cli.py lookup fer
python scripts/etymology_cli.py lookup serendipity --json
python scripts/etymology_cli.py sources fer
python scripts/etymology_cli.py roots --lang 古希腊语 --limit 40
python scripts/etymology_cli.py expand --file words.txt
python scripts/etymology_cli.py expand invisible deportation serendipity
```

- `lookup`：库内直接读；库外抓原文并写草稿。
- `sources`：列出某词素全部原文、站点、抓取日期、性质与备注。
- `expand/batch`：单词表逐个探源，最多 200，默认间隔 1.2 秒。
- `--no-ai`：强制只保存原文。

Skill 已安装为 `etymology-research`（项目内副本：`skills/etymology-research/SKILL.md`），规定：

- 先查库再联网；
- 没有原文只报缺口，不猜；
- 对外标注来源性质与链接；
- 无词根不硬拆；
- CLI 只写草稿，发布权在后台。

选择 **Skill + 本地 CLI** 而不是 MCP：整套流程只依赖 Python 标准库与本地 SQLite，不需要常驻服务或额外进程；Skill 可直接调用同一套命令，部署成本更低。

给外部 AI 的标准操作手册见 [docs/AI-词源扩充标准.md](docs/AI-词源扩充标准.md)：其中定义了先查库、抓原文、发布硬门、批量循环、目标词表与“词根/词缀只提案不自动建档”的边界。

---

## 八、API

### 公开接口

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/meta` | 总数、语言分布、AI 状态 |
| GET | `/api/letters` | 26 个字母 |
| GET | `/api/entries?type=root&lang=拉丁语` | 条目列表 |
| GET | `/api/entry/{id}` | 条目详情：chain / origin / evidence / words / partners |
| GET | `/api/words?q=&root=&morpheme=` | 单词列表 |
| GET | `/api/word/{word}` | 单词详情：parts / family（库外返回 404） |
| GET | `/api/lookup/{word}` | 库内单词或网络探源草稿；都没有返回 `research: null` |
| POST | `/api/research/word` | 为库外单词启动一次后台探源，返回 `job_id` |
| GET | `/api/search?q=` | 词素 + 单词联合搜索 |
| GET | `/api/books` | 词霸天下六册书目 |
| GET | `/api/book/{slug}` | 书目详情 + 词根节清单 |
| GET | `/api/book/{slug}/section/{no}` | 单节：词源、引申、词条（含词根位置） |
| GET | `/api/book-search?q=` | 仅在词霸天下语料内搜单词与释义 |
| GET | `/api/health` | 健康检查 |

### 后台接口（`/api/admin/*`）

- `GET /overview`
- `GET/POST /entries`、`GET/PATCH/DELETE /entries/{id}`（DELETE 支持 `force=1` 连带删除引用它的单词）
- `GET/POST /words`、`PATCH/DELETE /words/{id}`、`PUT /words/{id}/parts`（重写切分）
- `GET/POST /graph/edges`、`PATCH/DELETE /graph/edges/{id}`
- `GET/POST /sources`、`PATCH/DELETE /sources/{id}`
- `GET /research`、`GET/PATCH /research/{id}`、`POST /research/{id}/publish|retry`
- `POST /expand`、`GET /jobs`、`GET /jobs/{id}`
- `GET /log`、`GET /catalog`、`GET /entry/{id}/detail`

---

## 九、数据模型

```
entries(id, type, form, display, meaning_zh, meaning_en, language, etymon,
        origin_zh, chain_json, uncertain, extra_json, family_count,
        status, updated_at)
words(id, word, pos, gloss_zh, root_id, status, source_url, added_by, updated_at)
word_parts(word_id, seq, morpheme_id, surface, start_pos, end_pos, kind)
evidence(id, entry_id, label, site, page, quote, retrieved_at,
         url, tier, status, note, added_by, updated_at)
research(id, word UNIQUE, pos, gloss_zh, etymology_en, etymology_zh, summary_zh,
         source_site, source_page, source_url, source_tier, source_label,
         morphemes_json, root_id, confidence, status, note, created_at, updated_at)
research_jobs(id INTEGER PK, kind, query, total, done, failed, status, message,
              created_at, finished_at)
admin_log(id, action, target, detail, created_at)
graph_edges(id, src_kind, src_id, dst_kind, dst_id, rel, label, note, weight,
            directed, created_by, created_at, updated_at,
            UNIQUE(src_kind, src_id, dst_kind, dst_id, rel))
```

`graph_edges` 只存人工关系；构词关系仍以 `word_parts` 为唯一来源，避免同一事实存两份。表与索引由 `scripts/db_schema.py::ensure_graph_schema` 幂等创建，服务启动时自动执行，不需要单独迁移。

### 词霸天下语料表（`books / book_sections / book_words`）

不改动上面四张核心表，只追加三张独立表存书内原文事实，再用 `word_id`、`root_entry_id` 挂回主库：

```
books(id PK, slug UNIQUE, series, title, pdf_file, pdf_sha256, md_file,
      pages, section_count, word_count, imported_at)
book_sections(id PK, book_id, no, title, root_entry_id, forms_json, meaning_zh,
      page, etymology_zh, extension_zh, word_count, UNIQUE(book_id, no))
book_words(id PK, book_id, section_id, ord, word, ipa, gloss_zh, pos_json,
      freq_rank, freq_raw, tags_json, notes_json, page, raw_line,
      word_id, match_type, root_surface, root_start, root_end)
```

- `root_entry_id` / `word_id`：书内词根与词条挂到主库 `entries` / `words` 的 id；
- `match_type`：`literal`（词根字面出现在单词里，位置记在 `root_start/root_end`）或 `assimilated`（音变/派生化，不编造位置）；
- 同一词根在多册重复出现时按来源各存一节，`entries` 只有一条。聚合同根用 `GROUP BY root_entry_id`。

- `tier`：`official / academic / community / web`
- `status`：`published / draft / rejected`
- `word_parts.kind`：`morpheme` 或 `link`
- 来源优先存 `site + page`，后台可另填完整 `url`；公开页由 API 运行时拼链接。

---

## 十、重建与扩充

日常扩充走后台或 CLI，不会重建数据库。只有在修改 `data/seed/` 后需要重建：

```powershell
python scripts/build_db.py --force
```

`build_db.py` 现在带保护：

- 库已存在时，未加 `--force` 会直接退出，避免覆盖后台数据；
- 加 `--force` 会先用 `data/db/etymology.before-rebuild-时间戳.db` 备份旧库，再重建；
- 重建只还原 `data/seed/` 的初始数据，**后台新增的来源、探源草稿、单词不会自动回灌**；需要保留时应先导出或备份，再把旧库中的记录迁回。

重建会：

- 重新建 `entries / words / word_parts / evidence`；
- 调用 `ensure_schema()` 建后台表；
- 校验全部切分；
- 生成 Markdown。

后台修改或 CLI 新增后，同步 Markdown：

```powershell
python scripts/export_md.py
```

核查：

```powershell
python scripts/check_db.py
```

### 单词释义回填（`words.gloss_zh`）

2026-12-14 核查：`words` 40,621 条里 30,650 条 `gloss_zh` 为空（75.5%）。原因不在漏抓，而在发布链：释义只由 `seed`（284 条）和 `ciba`（词霸天下 PDF，6,070 条）两条线写入，之后的 `auto_approve`、`compound_*`、`form_of_publish`、`surface_analysis`、`supplement_etymology_template` 六条线按模板/切分/词源发布时全程不查词典，发布门只校验切分与证据、从不要求 gloss，于是越扩越空。

回填分三步，全部幂等、先 dry-run 再 `--apply`，来源记 `admin_log(action='gloss_backfill', detail=…)`：

```powershell
python scripts/backfill_gloss.py --download     # 下载 ECDICT（66MB → data/sources/ecdict.csv，已 gitignore）
python scripts/backfill_gloss.py                # 报告命中数；--apply 写回；--reclean --apply 只重洗本脚本写过的 ecdict 行
python scripts/fetch_gloss_online.py            # 有道 jsonapi 补 ECDICT 未命中；--weak --apply 改「X 的变形 / = xxx」这类弱释义
python scripts/derive_gloss.py                  # 剩余尾巴：别名解析 / 构词拼义 / CURATED 人工核定；--tidy --apply 去残留标注
```

| 来源 | 覆盖 | 说明 |
| --- | --- | --- |
| ECDICT（stardict CSV，MIT） | 30,565 | 770,611 条，中文 `translation` 直查；无屈折回查命中 |
| 有道词典 jsonapi | 2,155 | 47 条 ECDICT 未收录 + 2,108 条弱释义改写（`data/sources/youdao_gloss_cache.jsonl` 缓存，重跑不重复请求） |
| `derive_gloss.py` CURATED | 204 | ECDICT 与有道都无条目：英式拼写、WordNet 连字符复合词、罕见派生词；英文义据 en.wiktionary REST / WordNet，逐条核定 |
| `derive_gloss.py` 别名/构词 | 193 | 「= target」取目标词实义并标（同 target）；透明派生词按部件义拼 |
| `--tidy` 清洗 | 126 | 去残留 `<主美>` 标注与词性前缀 |

按「最终一道处理」统计这 30,652 条：ECDICT 29,207、有道 1,185、CURATED 122、别名解析 12、tidy 126。

清洗规则集中在 `backfill_gloss.clean_translation`：去 `[医]`/`<主美>` 领域标注、去 `n./vt./vi.`（含 `vi.,vt.` 连写）词性前缀、义项去重、`词条：整句解释` 只留词条义、`,` 转 `、`、截断 60 字。`is_weak()` 统一判定「无中文 / 只是 X 的变体 / 只是 = target 别名」为不可用，三个脚本共用。

结果：40,621 条全部有中文释义，`gloss_zh` 为空 0 条、弱释义 0 条。核查：

```powershell
python -c "import sqlite3; c=sqlite3.connect('data/db/etymology.db'); print(c.execute(\"select count(*) from words where gloss_zh is null or trim(gloss_zh)=''\").fetchone())"
```

遗留：`entries.meaning_zh`（词根/词缀义项）16,460 条为空，属词源侧缺口，与单词释义不是一条链；`seed / ciba` 原有 9,971 条释义里带 `n. …` 词性前缀与长解释，未动。

### 词缀证据与误定型纠正

`entries` 的词缀类型原先来自「首部件 → prefix、末部件 → suffix」的位置推断，不是证据。改用 Wiktionary（`_work/kaikki-en.jsonl`）的 POS 标注当依据：

```powershell
python scripts/build_affix_whitelist.py                    # 扫 kaikki → _work/affix_whitelist.json
python scripts/reclassify_affixes.py --dry-run             # 先看要改哪些
python scripts/reclassify_affixes.py --apply               # 落库（自动备份到 _work/backups/）
python scripts/blocked_breakdown.py                        # 模板词仍挡下的原因分桶
python scripts/dp_sim.py --n 400 --dump                    # DP 模拟；--db 指向旧库可做前后对比
python scripts/diff_word_parts.py --old <旧库> --new data/db/etymology.db   # 逐行比切分
```

判定规则：

- `form`（含 `extra_json.variants`）在 `affix_whitelist.json` 里 → 类型不动。`-phobia`、`-able`、`-gate`、`-way` 这类本身就是独立词，但 Wiktionary 有词缀义项，属真词缀。
- 不在白名单、且在 `data/wordlists/master.txt` 是独立词 → 改为 `root`；同形已有 `root` 条目则并入那条，不留同形重复。
- 既不在白名单也不是独立词（`hymeno-`、`viti-` 这类黏着形式）→ 不动。

`word_parts` 的 `surface / start_pos / end_pos` 与键集合不动；只有该行指向的条目类型被纠正时，`kind` 与 `morpheme_id` 跟着同步，否则 `validate_parts.py` 会报角色缺失。白名单与全量改动清单分别落在 `_work/affix_whitelist.json`、`_work/reclassify_affixes.json`，可复跑。

### 词缀 / 词根两栖（polyvalence）

英语里一个词形不排斥既是词缀又是词根：`pyro-` 是前缀，`pyrogenic` 里它当根；`crypt-` 是前缀，`decrypt` 里它是根。库里因此允许同形并存 prefix 与 root 两条，**用关联标明**，不是二选一。

```powershell
python scripts/build_polyvalent_roots.py --dry-run
python scripts/build_polyvalent_roots.py --apply      # 永远在 publish_templates --apply 之后再跑一次
```

规则：

- 模板需要某词形当 root、而库里只有它的词缀条目 → 建同形 root（id 用 `<form>.root` 避让，词形长度须 ≥3，与 `research.segment` 的 root 长度约束一致），`extra_json.polyvalent=true` + `related_affix`；词缀侧写 `related_root`，双向关联。
- 同形既有 root 又有词缀、且词形本身是 `master.txt` 的独立词 → 一律互相关联，避免新造出的词缀条目把真词根挤出 DP 目录（`-flash` 曾把 `flash` 挤掉，`flashing` 退化成 `f|lash|ing`）。
- `research.load_catalog` 只对**标了 `polyvalent` 的同形 root** 放行；未标记的（`ment`、`nes` 那类位置推断出来的假根）仍按原规则排除。
- `publish_templates.py` 发布后会新建词缀条目，所以两栖关联这一步要**跟着再跑一次**，否则新同形会重新遮住词根。

### 词源构词式全等（etym_compose）

DP-only 切分整体太脏（40 条抽检错切 17.5%），不能整批发。但其中一类可以：**`etymology_en` 原文自己写出的构词式**（`ab- + norm + al`、`xantho- + -phyll`）拼接后正好等于该词，**且与 DP 切分逐段一致**（段数、顺序、词面全同）。这是 Wiktionary 写出来的拆分，不是 DP 猜的。

```powershell
python scripts/publish_etym_compose.py --dry-run     # 出漏斗、40 条跨字母抽检
python scripts/publish_etym_compose.py --apply       # 备份 → 写库 → 导出
```

规则：

- 证据 = 构词式全等，**不接受 etymon-only**（`etymon` 只证明词根在原文出现过，证明不了切在该位置）。
- 结构门照旧：部件全在 `entries`、拼接全等、≥1 `root`、`morphemes_json` 非空、`word_parts` 行数 = 部件数。
- 复合型（`_work/tpl_compound.jsonl` 列出的词）不进 `words`，只留探源展示。
- 缺部件按位置补条目，`extra_json.provenance=etymology_expression`，允许 `df=1`。
- 每条发布写 `admin_log(action='words.publish_etym_compose')`，并记 `research.note = evidence:etym_compose | quote: <词源首句>`，可逐条回溯。

### 收录上限与未收录原因（DXK-74 更新）

当前口径与覆盖率：

| 项 | 值 |
|---|---:|
| 目标词表 `data/wordlists/master.txt` | 68,251 |
| 已进 `words` | **28,780（42.2%）** |
| 切分缺失 / 空 `morphemes_json` | 0 / 0 |
| `entries` | 15,875（766 前缀 / 14,562 根 / 521 后缀 + 26 字母） |
| `word_parts` | 59,955 行 |

可发布口径（缺一不发）：

1. **词缀型模板**（`_work/tpl_affix.jsonl`）：模板部件拼接全等，部件全在 `entries`；
2. **词源构词式全等 + 结构门**：`etymology_en` 原文写出的 `A + B` 拼接全等，部件全在 `entries`、≥1 root、残留合规；
3. **原文连字符写法 + 结构门**：词根以 `-rog-`/`rog-` 形式出现在原文，过拼接、root、残留、锚定、整词祖先门；
4. **已发布切分递归展开**：构词式里的整词基若已发布且本身有切分，展开到更深词根（`abnormal + -ly → ab|norm|al|ly`）；
5. **词形变形规则（DXK-77）**：构词式与词形差在已登记接缝规则（e 脱落/y→i/双写/前缀同化…）时，按规则还原后拼接全等才发，一词最多两处规则接缝；
6. **派生词基与词干变体（DXK-77）**：`crystal`/`accuse`/`educate` 这类自由词作派生基底（`provenance=derived_base`），`imagin- ← image` 这类词干（`provenance=stem_variant`）可作词根，须有结构化证据；
7. **推定切分（DXK-77，用户 2026-12-02 授权）**：无 Wiktionary 词源段的词，按「基底有词源 + 后缀为 kaikki 登记真后缀 + 词类相容 + 一条接缝规则还原全等」推定，标 `provenance=surface_analysis`，抽样 100 条语义复核错切率 ≤5% 才发。

政策门（与上面并列，不满足即不发）：

- **复合词守卫（两自由词拼接不进词族）**：切分恰好 2 个部件、两个 `surface` 都在 `master.txt`（都是自由词）、且两者在 `entries` 里都不是 `prefix`/`suffix` → 判为自由词复合，留在探源展示，不进 `words`。发布门（`review_proposals.py` 结构门 + `admin_api._publish`）与已发布数据清理用同一判据。

DXK-74 口径修订（2026-12-02）：**显式构词式即证据，锚定门与整词祖先门不适用于 compose 路径**。
`abnormal` 的原文就是 `ab- + normal`，把 `normal` 判成「整词祖先」是把证据当反证（DXK-69 结论）。
该口径只对 compose 路径生效，模板路径与 DP-only 仍按原门。

2026-12-02 复核与回滚：kaikki `compound`/`com` 名单 4,237 词，与已发布交集 445。首轮撤 430 条，复核发现 404 条是早期已发布（按边界不应撤），恢复 403 条；另恢复 78 条词缀型（`handful`、`atonement`），净回滚 6 条纯自由词复合。`words` 18,815 → **18,808**；现存 compound 模板命中 **62 条（0.35%）**；911 条历史复合词由 `words.compound_revert` 回滚，其中 11 条按构词式连字符恢复。15 条拉丁/希腊词源层复合保留；无模板自由词直拼 1,040 条只出清单待定。

未收录 39,471 词的原因分布（`python scripts/uncaptured_report.py` 生成）：

| 原因 | 词数 | 说明 |
|---|---:|---|
| `no_etymology` | 6,741 | Wiktionary 条目本身没有 Etymology 段（`etymology_text` 与 `etymology_templates` 皆空） |
| `etymology_junk` | 2,608 | 原文是 Wiktionary 词源树碎片，摘不出构词式 |
| `no_morpheme` | 172 | 模板路径缺部件 35、构词式路径缺部件 157；单字母部件不建条 |
| `structure_fail` | 4,248 | 复合型政策、无 root、位置冲突、残留超标 |
| `dp_only` | 25,405 | 无模板/构词式证据，只能 DP 猜 |
| 可发未发 | 297 | 旧结构门全过但被 DXK-77 新门（复合词/词类位置/规则证据）拦下 |

五类合计 39,174，加「可发未发」297 = 未收录 39,471，账与 68,251 − 28,780 完全吻合。

**为什么是 42.2%**：`dp_only` 的零残留池 40 条抽检错切率 **25%**（DXK-72），再往下扩只能靠猜；`no_etymology` 的 6,741 词是 Wiktionary 本身没给词源段（多为派生形/屈折形，词源只在基底词条里）；`structure_fail` 里主要是自由词复合与专名，按政策不进词族。DXK-77 用词形变形规则 + 派生词基 + 推定切分累计新增 5,831 条：2,562 条规则接缝（`abatable = abate+able`、`crystallize = crystal+ize`）、679 条补导词源后新可发、385 条 R12（e+-y，`icy = ice+y`）与补导增量、2,590 条 `surface_analysis` 推定切分（`aeration = aerate+ion`）；另校正 7 条推定切分（`factorise`、`gamy` 等）。**其余仍只作词源探源展示**。

导出与校验：

```powershell
python scripts/uncaptured_report.py   # 未收录原因报告 → data/reports/uncaptured.json + .md
python scripts/verify_export.py       # 全量导出 + 索引/草稿/信息源计数核对 + 20 条切分抽检
```

---

## 十一、前端与后端分开部署

- 8000 端口托管时，前端走同源 `/api/...`；
- 其它端口或 `file://` 时，自动指向 `http://127.0.0.1:8000`。

```powershell
.\run_backend.ps1   # API
.\run_frontend.ps1  # 静态前端 5173
```

生产环境把 `frontend/` 放任意静态服务器，把 `frontend/assets/js/api.js` 的 `BASE` 改成线上 API 地址即可。后台页面同理。

---

## 十二、技术栈与已知边界

- Python 3.13 + FastAPI + Uvicorn + SQLite（标准库 sqlite3，无 ORM）
- 原生 JS + CSS 变量双主题；Cormorant Garamond + Noto Serif SC
- 无 npm、无打包、无框架

边界：

- Etymonline 直连被 Cloudflare 403，一手来源统一用 Wiktionary，字母史辅以 Wikipedia；
- 无 OED / Merriam-Webster 授权数据，因此现状是「社区来源 + 显式非官方标注」，不是官方词典；
- 词素库 15,875 条（14,562 词根 + 766 前缀 + 521 后缀 + 26 字母），不是全部印欧词根；
- 单词覆盖率 42.2%（28,780 / 68,251）：剩余词约六成不是词根词缀结构，只能作探源展示，不进词族；
- 网络探源依赖 Wiktionary 页面质量，机器切分只表示匹配程度，需后台审核后进入词族；
- 未配置 AI 时中文摘要为空，这是刻意的「不编造」默认。

---

## 十三、词霸天下 PDF 语料

宋老师《词霸天下》六册 PDF（第 1 期 1–13 根、第 2 期 14–142 根、终极版第 2 季第 1–3 讲重复 17–75 根但词条更多）已转成可入库数据并入本库。

### 数据位置

| 路径 | 内容 |
|---|---|
| `data/book/ciba/md/ciba-1..6.md` | PDF 正文逐行还原（去页眉页码，跨行词条已合并） |
| `data/book/ciba/json/ciba-1..6.json` | 结构化：cover / sections / words（含 ipa、gloss、pos、词频、标签、页码） |
| `data/book/ciba/manifest.json` | 六册的 PDF 路径、sha256、页数、节数、词数 |
| `data/book/ciba/import-report.json` | 最近一次导入的统计 |

`md` 与 PDF 正文做过字符级比对（去空白后全等），6/6 MATCH：

```powershell
python scripts/ciba_book.py verify
```

### 脚本用法

```powershell
python scripts/ciba_book.py extract   # PDF -> MD / JSON / manifest（默认读 E: 盘源目录，可 --pdf-dir 覆盖）
python scripts/ciba_book.py verify    # MD 与 PDF 正文逐字符比对
python scripts/ciba_book.py import    # 建 book_* 表并导入（自动先备份 DB 到 _work/backup/）
python scripts/ciba_book.py report    # 打印导入后的库内统计
```

`extract` 的 PDF 读取会先复制到 `_work/pdf_cache/` 并按「大小相同 + 页数 > 0」校验，失败重拷，避免网络盘/存档盘读不全时 MuPDF 只解析出第一页。

### 入库口径

- **只补空字段**：既有 `entries` / `words` 条目只填 `meaning_zh`、`origin_zh`、`display`、`gloss_zh`、`pos`、`root_id` 等空值，不覆盖已有值，也不改既有 `entries.type`；
- **词根 id 复用**：优先复用库里已有、`type='root'`、义项有共同汉字的变体（`-vis- = -vid-` 落到 `vid`，`-circ- = -cycl-` 落到 `cycl`），避免同根两 id；否则新建；变体名已被词缀占用时（`helic`、`di`、`sur`、`scape`）用 `<form>.root`，不改词缀类型；
- 同号不同主形式是两个词根（41 `-cept-` 拿 / 77 `-capit-` 头），分别挂；
- `word_parts` 只给「新词」或「尚无拆分」的词补一条根部件，已有拆分一字不动；
- 书内 4–6 与 2/3 覆盖相同词根，按来源各存 `book_words`，规范词表按 `word` 去重。

### 当前规模

| book | 页 | 节 | 词条 |
|---|---|---|---|
| ciba-1 第1期 入门 | 77 | 13 | 1,598 |
| ciba-2 第2期 进阶 | 297 | 92 | 6,058 |
| ciba-3 第2期 进阶（续） | 113 | 37 | 2,255 |
| ciba-4 终极版 第2季 第1讲 | 105 | 27 | 2,174 |
| ciba-5 终极版 第2季 第2讲 | 48 | 21 | 956 |
| ciba-6 终极版 第2季 第3讲 | 46 | 11 | 933 |

合计 686 页、201 节、编号 1–142 各对应一个词根 id，无重号；13,974 条词条（9,828 个唯一词）。终极版重讲的 58 个词根与第 2 期同号同 id；`-cap-`、`-van-` 在书里各被两个不同词根借用（41 拿 / 77 头，25 空 / 90 前），按号分别建档。本次导入新增 62 个词根条目、6,073 个新词、6,073 条 `word_parts`，补空词根字段 60 条、补空单词字段 3,618 条；词根字面定位 13,602 条（97.3%），其余 372 条标 `assimilated` 且不写位置。

已知瑕疵（源自 PDF 本身，未擅改）：4 条无中文释义（`transformed`、`trophy-class`、`oxygen-carrying`、`point-of-use`）、57 条同节重复、927 条无词频、原书 `to flod` 等笔误保留原样。

### 前台入口

`/book/`：按「书 → 词根节 → 词条」浏览，词根在单词中的落点高亮，同节可一键进入默写（看释义写词、回车检查、不会看答案计错）。
