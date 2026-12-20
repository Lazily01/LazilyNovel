# 层级写入链根因调查报告

> 调查对象：novel 96《许三观卖血记》重建后 `parents=23 tiers=0 root_count=0 avg_depth=0.0 max_children=14(天下)`，以及 `丝厂→天下`、`五星桥→医院厕所` 等荒唐关系。
> 方法：只读代码 + 日志取证（`backend/logs/backend.log`、`backend/logs/dev-server.log`）、`codegraph`/`grep` 静态核对。**未修改任何代码，未跑 alembic/npm，未重启服务。**

## 一句话结论

用户看到的这组统计**不是** `compute_hierarchy_health` 产出的，而是 v2 GeoOrchestrator 侧 `HierarchyMetrics.compute` 的产物（`geo_skills/snapshot.py:109-191`）：它的**度量宇宙是 `location_tiers`，而 `location_tiers` 为空**，所以凡是从 tiers 推导的量（`avg_depth/root_count/total_locations`）全部塌成 0，只有从 `location_parents` 推导的 `max_children=14` 与 `total_parents=23` 是真的。真正的病根是 **tiers 恒空**；而 tiers 恒空由三处「接线断裂」叠加造成（上游 import 缺失、v2 管线无 bootstrap、唯一注入器 `ConsolidatorSkill` 从未接线），再被一次「空值覆盖写」钉死。

## 统计数字来源（头号结论）

**唯一同时产出 `{parents, tiers, root_count, avg_depth, max_children}` 的位置：`backend/analysis_engine/src/services/geo_skills/snapshot.py:109-191`（`HierarchyMetrics`）。**

| 用户报告 | 代码出处 | 证据 |
|---|---|---|
| `parents=23` | `snapshot.py:177` `total_parents=len(parents)` | parents 来自 `location_parents`，非空 |
| `tiers=0` | `snapshot.py:176` `total_locations=len(tiers)` | **tiers 指 `location_tiers`，不是层级种类数** |
| `avg_depth=0.0` | `snapshot.py:150-151` `depths = {loc: _depth(loc) for loc in tiers}` → `if depths else 0.0` | tiers 空 ⇒ depths 空 ⇒ 0.0 |
| `root_count=0` | `snapshot.py:162` + `:173` `roots = [loc for loc in tiers if loc not in parents]` | tiers 空 ⇒ roots=[] ⇒ 0 |
| `max_children=14(天下)` | `snapshot.py:155-160` 用 `parents.items()` 数 children | 与 tiers 无关，所以它没塌 |

**实证日志（一字不差）：**

```
backend/logs/backend.log:153832  Snapshot saved: novel=96 v12 tag=edmonds
                                 depth=0.00/0 roots=0 max_ch=14(天下) locs=0
```

该行由 `snapshot_store.py:114-117` 打印 `metrics.summary()`（`snapshot.py:184-191`）。整条重建链上该组合**从 v0 到 v12 完全没变**：`backend.log:137897(v0,import) → 138618(v1,votes) → 138626(v2,edmonds) → 139780/139787 → 142512/142520 → 142634 → 146386/146393 → 153825/153832`，`locs=0` 一次都没变过，`max_ch` 则从 0 单调爬到 14。

**已排除的候选（都查过，不是来源）：**
- `utils/topology_metrics.py:164-252` `compute_hierarchy_health`：任何返回路径都不含 `tiers` 键（`:181-183` 与 `:241-252`），且 `:208-209` 决定 `avg_depth` 在 23 条关系下数学上不可能为 0 —— 与已知事实 3/4 一致，排除。
- 前端：`grep -rn "avg_depth" frontend/src` **零命中**；`MapPage.tsx:877` 只显示 `res.root_count`。即这组数字**从未渲染到 UI**，用户是从日志 / DB `metrics_json` 看到的（`snapshot_store.py:83-91` 落库字段含 `avg_depth/root_count/max_children/total_locations`）。
- `utils/eval_dashboard.py:147-177`：`golden_map` 不含《许三观卖血记》⇒ 返回 None，不参与。

> **口径 bug 掩盖了数据 bug**：`HierarchyMetrics` 把 tiers 当成"已知地点全集"，于是 tiers 空时它输出的不是"警告"而是"一切正常但空空如也"。严重度 **P0**（这是故障潜伏两个多月的可观测性根源）。

## tiers 为什么没落盘（含是否属于「接线断裂」）

**是接线断裂，而且有三处 + 一次空值覆盖写。**

**① 上游生产者（唯一能凭空造 tiers 的路径）整体失效 —— 与 a8dc832 同型**
`world_structure_agent/agent.py:56-65` `load_or_init()` 引用 `world_structure_store`；`agent.py:73-165` `process_chapter()` 才是 `_classify_tier` 的调用者、才是 tiers 的**唯一原生生产者**。
日志铁证（req=c27535c19e264ba1，即 96 的整本重分析）：
```
backend.log:146688  WorldStructureAgent init failed for 96: name 'world_structure_store' is not defined
backend.log:147605/147615/147836/148054/148902/148912/150817/150827/150839/151477/152117/152337/152976 …
                    WorldStructureAgent.process_chapter failed for chapter N, continuing with last known good state
```
**每一章都失败**（traceback 指向 `agent.py:58`）。所以 96 的 `ws.location_tiers` 从未被建立。修复落在 `analysis_engine/src/services/world_structure_agent/_context.py:24-34`（注释明写"本包从单文件拆成 mixin 时漏搬了大部分 import…清单照拆分前的原文件逐行恢复"），即 a8dc832。严重度 **P0**。

**② v2 管线没有任何 tiers bootstrap 步骤**
`api/routes/world_structure/routes.py:417-421` 与 `analysis_service/post_analysis.py:34-37` 注册的是
`TierClassifier → VoteBuilder → KnowledgePrior → EdmondsResolver (→ SuffixNormalizer)`。
其中 `TierClassifier` 只是**改写器不是生成器**：
- `tier_classifier.py:112` `for loc_name, old_tier in snapshot.location_tiers.items():`
- `tier_classifier.py:121` `effective_tiers = dict(snapshot.location_tiers)`，Phase 2（`:134-140`）也只遍历 `effective_tiers`
- ⇒ **tiers 为空时两个阶段都是空循环 ⇒ `tier_updates={}` ⇒ 永远为空**（自锁闭环）
日志佐证：每一次都是 `GeoSkill [层级分类] completed in 1~8ms: 0 votes, 0 overrides`（`backend.log:153821`、`dev-server.log:37/72/127/201/234/283/319`）。

**③ 唯一能注入 tiers 的 skill 从未接线（死代码）**
`geo_skills/consolidator_skill.py`（`ConsolidatorSkill`，`consolidate_hierarchy` 的 GeoSkill 封装）在全仓
`grep -rn "ConsolidatorSkill"` **只命中它自己的定义（:1、:17）**，从未 `add_skill`。而 `consolidate_hierarchy` 恰恰是唯一会把 `天下`/`Continent`/province 写进 tiers 的地方（`consolidate.py:469-474`）。严重度 **P0**。

**④ 空值覆盖写把结果钉死**
`geo_skills/orchestrator.py:186-187`：
```python
ws.location_parents = dict(snapshot.location_parents)
ws.location_tiers   = dict(snapshot.location_tiers)   # ← 无条件用（空的）快照 tiers 覆盖 DB
```
`:226` `world_structure_store.save(...)` 落库。即使 DB 里原本有 tiers，也会被这次写清空。

**⑤ 顺带确认：v1（rebuild.py）这条接线是通的，但也救不了**
`rebuild.py:362-370` 调用 `consolidate_hierarchy` → `ctx.new_tiers` → `:582` 放进 SSE `result.location_tiers`
→ 前端确实回传（`MapPage.tsx:874`、`EncyclopediaPage.tsx:1091` → `api/client/world.ts:98-112`）
→ `routes.py:91-92` `ws.location_tiers = body.location_tiers`。**没有断线**。但它同样只能拿到"consolidate 处理过的 tiers"，无法凭空给 23 个地点分类；且 96 实际跑的是 v2/自动路径（日志里出现 `层级分类`/`知识先验` skill 名，只存在于 v2 管线）。

**级联影响（tiers 为空同时废掉以下路径，全部静默）**：
- `rebuild.py:59-68` 过时 tier 修正（遍历 `ws.location_tiers.keys()`）
- `rebuild.py:92` / `routes.py:153` 世界层级重检（`set(ws.location_tiers.keys())`）
- `orchestrator.py:202-206` 层级重检、`:248-279` `_inject_layer_roots`（tiers 空 ⇒ `uber_root=None` ⇒ `return`）
- `consolidate.py:55` `all_known = set(location_tiers.keys())` = **∅**（整个 consolidate 的宇宙为空）
- `helpers.py:339-356` `_is_foreign_novel` 用 `set(location_tiers.keys())` 判定 ⇒ 恒 False
- `vote_builder.py:107` `known_locs = set(tiers.keys())` = ∅ ⇒ `:111` 把除 uber_root 外的**所有** baseline 父关系丢弃（日志实证 `Baseline: 2 parents injected`）

## 荒唐父子关系的成因

**(a) `天下` 兜底吸走一切 —— 三处硬编码，是"算法兜底"不是"LLM 抽取"**
1. `hierarchy_consolidator/consolidate.py:469-474` Step 6：`uber_root = "天下"`，若不在 tiers 就写入 `location_tiers["天下"] = _ROOT_TIER`（`geo_data.py:163` `_ROOT_TIER="world"`）、`all_known.add("天下")`。**对所有"非 fantasy/urban 且非外国"的小说强制注入一个 `天下(world)` 根。**
2. `hierarchy_consolidator/helpers.py:307/319-324`（`_tiered_catchall` 的 D.5）：`if not saved_ok and orphan_rank <= 4: _safe_set_parent(orphan, uber_root, …, f"catchall-adopt:{orphan}")` —— **city 及以上的孤儿直接挂 天下**。
3. `geo_skills/edmonds_resolver.py:56-57` `uber_root = "天下"  # last resort`；`:136-139` 给每个节点补 `天下→node` 的 `0.001` 兜底边。无票节点在最大生成树里**必然**成为 天下 的直接子节点。
⇒ 这解释了 `丝厂→天下`、`供血室→天下`、`候船室→天下`、`医院→天下`、`戏院→天下`。
日志佐证：`max_ch` 从 `4(天下)`→`5`→`11`→`14(天下)` 单调增长而 `locs=0` 不变（`backend.log:138626 → 139787 → 142520 → 153832`）。

**(b) 有些"荒唐"其实是正确的**
`产房→医院`（医院里的产房）、`戏台→戏院`（戏院里的戏台）是正确父子。说明这条链**不是全错**，而是"LLM 局部判断 + 算法兜底/方向漂移"的混合产物。**不要一刀切回退。**

**(c) 方向颠倒型（如 `五星桥→医院厕所`）—— LLM 抽取方向 + 校验被 tiers 空静默废掉**
最可能路径：LLM 抽取产出 `contains(source=医院厕所, target=五星桥)`，被原样采信。`geo_skills/vote_builder.py:165-172` 本有方向自校验：
```python
s_rank = s_suf if s_suf is not None else TIER_ORDER.get(tiers.get(src, "city"), 4)
t_rank = t_suf if t_suf is not None else TIER_ORDER.get(tiers.get(tgt, "city"), 4)
if s_rank > t_rank: src, tgt = tgt, src       # 交换方向
```
**`tiers` 为空 ⇒ 两侧都落默认 `"city"`=4 ⇒ `s_rank == t_rank` ⇒ 不交换 ⇒ 原样采信。** 同一默认值问题也存在于 `consolidate.py:209-210` 与 `consolidate.py:335-338` 的 Step 2b inversion 修复（`location_tiers.get(x,"city")` 双双默认 city ⇒ `parent_rank == child_rank`，只有 `_is_sub_location_name(parent) and _is_geographic_name(child)` 才触发修复，大部分颠倒关系漏过）。
严重度 **P1**。

**(d) 棘轮放大——错误关系会被后续每一轮当"基线"保留**
`edmonds_resolver.py:157` `base_parents = dict(snapshot.location_parents)`；`:192-213` 只用 Edmonds 补孤儿。
日志实证：`EdmondsResolver (incremental): 19 base parents preserved, 4 orphans filled by Edmonds, 0 cycles repaired` → 19+4=23（`backend.log:153831` 附近）。**上一轮写错的关系，下一轮被当成"LLM 基线"保留并继续长。**

## 是 bug 还是题材不匹配

**两者都有，且互相放大。但"后缀识别只认修仙"这个假设不成立 —— 真正的题材不匹配在「根节点定义」与「兜底策略」上。**

**① 题材不匹配（架构层，确实存在）**
层级体系为修仙/奇幻设计：`TIER_ORDER` 含 `realm`（`world_structure_agent/_context.py:203-206`）、`topology_metrics.py:235` `_OK_ROOT_TIERS={"world","continent","region"}`、`rebuild.py:389-405`「大洲保护：continent 必须是 uber_root 直接子节点」、`tier_classifier.py:246-248` `X部洲→continent`、`consolidate.py` 把 `_PROVINCES` 映射为 `continent`（`geo_data.py:147/162`）、`tier_classifier.py:22-25` 的 `_TIER_RANK` 含 `realm`。对《许三观卖血记》（县城 + 丝厂/医院/戏院）会凭空造出「天下(world)」这一级。

**② 但后缀表本身是题材中立的（此假设被证伪）**
`_context.py:260+` 的 `_NAME_SUFFIX_TIER` 覆盖现实城市（上海/珠海/县城/胡同/码头）、建筑（客栈/当铺/酒楼/书院）、科幻（太阳系/银河系）、行政（自治区/直辖市）。**不能把问题归给后缀表。**

**③ 可定位的 bug：genre 分支漏了 `"realistic"`**
`hierarchy_consolidator/consolidate.py:156`：
```python
skip_chinese_geo = genre in ("fantasy", "urban") or is_foreign
```
而 `"realistic"` 是真实存在的类目（`_context.py:194-201` 关键词：省/市/县/公社/大队/生产队/工人/农民/知青/高考…与本书高度吻合），且 `scan_heuristic.py:464`、`spatial_layers.py:64`、`llm_ops.py:46/149` 都**显式**处理了 `"realistic"`。
⇒ **现实题材被送进"中国历史地理"分支**：`_PROVINCES`/`_PREFECTURE_TO_PROVINCE` 桥接 + Step 6 硬编码 `天下` + `_tiered_catchall` 挂 `天下`。`llm_ops.py:45-48` 说明作者知道 `"realistic"` 要单独处理，**这里是漏判**。严重度 **P1**。

**④ 附带误判：`is_foreign` 在 tiers 空时恒为 False**（`helpers.py:339-356` 用 `set(location_tiers.keys())` 当宇宙）⇒ 又一次级联误判。

**裁定**：P0 = 「tiers 恒空」（让整棵树的数据与度量全失效）；P1 = 「现实题材走了修仙/古代地理分支」（让即便有数据也是语义错的树）。

## 修复方案（按优先级）

**P0-1 先让数字说真话（度量口径）**
`snapshot.py:150/162/176`：宇宙从 `tiers` 改为 `set(tiers) | set(parents) | set(parents.values())`；`summary()`（`:184-191`）同时打印 `locs` 与 `parents`。使 tiers 空时 `avg_depth` 不再假 0。

**P0-2 让 tiers 能冷启动**
`tier_classifier.py:112/121`：`universe = set(snapshot.location_tiers) | set(snapshot.location_parents) | set(snapshot.location_parents.values())`，对 universe 中**缺 tier** 的地点调 `agent._classify_tier(name, loc_type, parent, level)`。空 tiers 时也能产出分类。

**P0-3 把 `ConsolidatorSkill` 接到 v2 管线**
`routes.py:417-421` 与 `post_analysis.py:34-37`：在 `edmonds` 之后、`suffix` 之前加 `orch.add_skill("consolidate", ConsolidatorSkill(...))`。它是"注入 `天下`/province/continent tier + 孤儿收养"的缺失环节。

**P0-4 禁止空值覆盖写**
`orchestrator.py:187` 改为并集或非空才覆盖：
`ws.location_tiers = {**ws.location_tiers, **snapshot.location_tiers}`；并在 `:226` 前断言 tiers 覆盖了 parents 涉及的地点集。

**P0-5 重启后端再复验（顺序不可颠倒）**
`_context.py:34` 的 import 修复（a8dc832，2026-09-11 00:46 落盘）**必须配合进程重启**才生效。复验判据：`层级分类 ✅` 之后 `locs` 必须 > 0；`tag=tier` 快照必须出现（见「存疑」1）。

**P1-1 把 `"realistic"` 加入 `skip_chinese_geo`**
`consolidate.py:156` → `genre in ("fantasy","urban","realistic")`；现实题材不得注入 `天下`。

**P1-2 `天下` 去硬编码**
`consolidate.py:470`、`consolidate.py:362`、`edmonds_resolver.py:57`：改为"从 tiers 找 `tier=="world"` 的节点；找不到就**不注入**，允许森林/多根"。`helpers.py:319-324` 的 D.5 兜底在 `uber_root is None` 时本就跳过（该分支已支持），无需改。

**P1-3 修方向校验的默认值**
`vote_builder.py:168-169`、`consolidate.py:209-210`、`consolidate.py:335-338`：`TIER_ORDER.get(tiers.get(x,"city"), 4)` 的默认值改为 `None` 并**跳过比较**（未知就不判方向），消除"双双默认 city ⇒ 不交换"的静默放过。

**P1-4 打断棘轮**
`edmonds_resolver.py:157/192`：`base_parents` 进入 Edmonds 前先做一次荒唐关系清洗（父为 `building/site` 而子为 `city` 及以上 ⇒ 丢弃；父为 uber_root 且存在更具体的公共祖先 ⇒ 重挂）。

**P1-5 让「✅」不再骗人（可观测性）**
- `geo_skills/base.py:52-56` 日志补 `len(result.tier_updates)`（现在只打 votes/overrides，所以 `层级分类 ✅ 0 votes, 0 overrides` 恒为 0，是假的"无事发生"）。
- `orchestrator.py:141-148`：tiers 为空时把 `深度=0.0` 改为 `深度=??（无分类数据）`。
> **"层级分类 ✅ + 深度 0.0" 正是本次故障潜伏至今的直接原因。**

**数据修复（针对已写入的 23 条关系）**
1. **零风险重置**：`backend/var/world_structure_backup_96.json`（已核实 `location_parents:{}`、`location_tiers:{}`）是干净基线，直接回填 `location_parents`/`location_tiers` 即可清空全部荒唐关系。
2. 若想保留正确关系：只保留 `产房→医院`、`戏台→戏院` 这类"子节点为父节点的从属设施、且父 tier > 子 tier"的边；**所有父节点为 `天下` 的边全部删除**（现实题材不应存在这一级）；`五星桥→医院厕所` 直接删。
3. 删完必须同时重置 `location_layer_map` / `location_tiers`，否则 `_inject_layer_roots`（`orchestrator.py:198-224`）与地图布局仍会按旧层级计算。
4. ⚠️ **在 P0-3/P0-4 修好之前，不要用 `/hierarchy-rollback`**（`routes.py:456-476`）：它会调 `apply_to_world_structure()`，把空 tiers 再覆盖回去一遍。

## 存疑 / 未能确证的部分

1. **运行中的进程与 HEAD 不一致（原因未确证，但现象确凿）。**
   HEAD 的 `orchestrator.py:124` 对**每个** skill 无条件 `store.save` 并打印 `Snapshot saved: … tag=<tag>`。但 `backend/logs/backend.log` 里 5 个 skill 运行（层级分类/投票构建/知识先验/层级优化/后缀归一）只出现 `tag=votes` 与 `tag=edmonds`（`:153825`/`:153832`），`tag=tier`（0 次）、`tag=prior`（0 次）、`tag=suffix`（0 次）。对照 `backend/logs/dev-server.log`（08-21）的 4-skill 运行有 `tag=tier`（`:38`）却无 `tag=prior`。两种候选解释：(a) 当时运行的构建与磁盘 HEAD 不同（改了代码没重启）；(b) 该构建的落盘有静默失败。**我无法检查运行中的进程，必须在重启后重放一次并核对 tag 数量才能定论 —— 未做任何修补。**
2. **`五星桥→医院厕所` 的确切来源未 100% 钉死。** 我给出的机制（`contains` 抽取 + `vote_builder.py:165-172` 方向校验因 tiers 空而失效）是代码上唯一能产生该方向的路径，但**我没有 DB 读取权限**，取不到 chapter_facts 里那条原始 `contains` 来对证；23 条关系的完整清单也只能靠日志推断，未全量核对。
3. **时间线存在未解释的矛盾。** 日志显示 96 在 `09-08 21:00 → 09-09 00:29` 期间 parents 从 0 长到 23；而已知事实说 `world_structure_backup_96.json`（01:07）里 parents 为空。若 01:07 晚于 00:29，则中间发生过一次清空/重建，**是谁重置的、怎么重置的，未查清。**
4. **用户"从哪里看到这组数字"未在前端找到落点。** `grep -rn "avg_depth" frontend/src` 零命中，`MapPage.tsx:877` 只看 `root_count` ⇒ UI 甚至不显示"深度 0.0"。我按数值指纹判定来源为 `HierarchyMetrics`（日志行逐字吻合），但**没有代码把它渲染到界面**，建议请主理人确认用户当时的观察口径（日志 / DB / 其他脚本）。
