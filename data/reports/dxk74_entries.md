# DXK-74 ②：词素类型清理与切分重建

生成时间：2026-12-02　数据库：`data/db/etymology.db`

## 1. entries 改类型（只动本轮新建条目）

| 方向 | 条数 |
|---|---:|
| suffix → root | 33 |
| prefix → root | 32 |
| root → prefix | 26 |
| root → suffix | 13 |
| **合计** | **104** |

另新建同形角色条目 423 条（`kin.suffix`、`after.prefix` 这类），其中 308 条在收尾时无任何引用，已做依赖检查后删除并记 `admin_log`；**保留 153 条被引用角色**。`entries` 12,456 → 12,609（765 前缀 / 11,301 根 / 517 后缀 + 26 字母）。

判定只用两个证据源：`etymology_en` 构词式的连字符（`after-`→prefix、`-kin`/`-ability`→suffix、裸写→root），加 kaikki 词缀白名单（prefix 2,353 / suffix 1,459）；自由词的 root 条目不改类型，词缀角色走同形副本。

## 2. 重建切分的词数

**2,023 词**：`word_parts` 的 `kind` / `morpheme_id` 与 `research.morphemes_json` 同步重建，拼接全等 100%。
覆盖两类：① 本轮发布词（按各自原文构词式重定角色）；② 早期已发布但 `morphemes_json` 与 `word_parts` 漂移的词（只同步缓存与错角色，不重切分、不删词）。

## 3. 错类型残留

`validate_parts`：**0 行 / 0 种**（含 variants）。

抽查三个点名案例：

| 词 | 之前 | 现在 |
|---|---|---|
| `afterbirth` | parts `after(root)+birth(root)`，mj 仍写 `birth: suffix` | `after(prefix) + birth(root)`，mj 同步 |
| `catkin` | `cat(root) + kin(root)`（挂 `kin.root`） | `cat(root) + kin(suffix)`，原文 `cat + -kin` |
| `acceptability` | `accept(root) + ability(root)` | `accept(root) + ability(suffix)`，原文 `accept + -ability` |

## 4. words 与复合占比

| 项 | 值 |
|---|---:|
| `words` | **17,874（26.2%）**（含 911 条历史复合词并发回滚） |
| compound 模板命中合计 | **62（0.35%）**（47 英语 + 15 拉丁/希腊） |
| ├ 早期已发布（按边界恢复） | 403 |
| ├ 本轮词缀型（复核恢复） | 20 |
| └ 本轮纯自由词复合（保留 draft） | 6 |
| 拉丁/希腊词源层复合（保留） | 15 |
| 无模板自由词直拼（只出清单） | 1,040（5.53%） |
| 两部件均为自由词且非词缀 | 998（5.31%） |

说明：首轮回滚误伤 404 条早期已发布词（均为 `auto_approve`，无 seed），已按「不碰早期已发布」边界恢复 403 条（1 条缺件未恢复）；78 条词缀型（`handful`、`atonement`）按实际切分恢复。

## 5. 回归

`test_segmentation` 10/10、`test_ancestor_guard` 6/6、`test_anchor_gate` 7/7、`test_etymon_precision` 7/7；`export_md.py` + `verify_export.py` 全过。

## 复跑

```powershell
python scripts/restore_rolled_back.py --dry-run
python scripts/cleanup_entry_types.py --dry-run
python scripts/prune_unused_roles.py --dry-run
python scripts/validate_parts.py
```
