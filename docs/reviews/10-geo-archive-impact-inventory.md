# 冻结区（地图/地理子系统）归档 · 影响点与改动清单

> **评审稿** · 2026-09-19 · 供第二方 AI 核对
> 上位文档：`docs/adr/ADR-0002-freeze-geo-map-subsystem.md`
> 本稿只做**盘点**，未改任何代码（唯一已改的一处见 §7）。
>
> ---
> **第二方核对记录（ZCode，2026-09-19 · 全程只读实测复现）**
>
> 规模数字、切缝、消费者清单已逐条复现，**骨架成立、A 档方向可用**。已就地订正 11 处
> （改动处均标 `⟪订正⟫` 并附证据）：① §0 行数与集合口径 ② F1 依赖与行数 ③ F4/F7 笔误
> ④ §3 补 `_classify_tier` 读 `self.structure` ⑤ §4「两次 LLM 投票」不成立
> ⑥ §5.2 启动自检点错目标 ⑦ §5.4 前端函数名 3/5 不存在 ⑧ §6.1 字段实际在 `structure_json` 内
> ⑨ §7 描述收窄 + 补「`map.py` 自己也是写入方」 ⑩ §8 V4 补预期端点数、§10 的 Q1/Q2/Q3/Q7 订正
> ⑪ §11 补 B 档参数名与 ADR 决策③ 落实状态。
>
> **一处需作者本人裁决**：§2「作者从未主动用过地图」与本 ADR §0/§3 记载的作者反馈直接冲突，
> 而它是「零可见损失」这句结论的地基 —— 见新增的 **§12**。
> ---

---

## 0. 摘要（先看这三句）

1. **冻结区 15,957 行不是一个整体需求。** 其中 **10,160 行** ⟪订正：原写「约 10,400」，比 §5.1 表内八项之和夸大 2.4%⟫ 是「层级重建 / 空间补全 / 层级编辑」这条**功能链**，它和地图的**读取**路径**完全解耦**；剩下 **7,980 行**（4,322 + 1,878 + 1,780）才是地图本身。
   ⚠️ ⟪订正：集合口径⟫ **10,160 里只有 7,977 行属于 ADR-0002 冻结的那 15,957**（geo_skills 3,378 + world_structure_agent 3,167 + hierarchy_consolidator 1,432）；另 2,183 行（spatial_completion_agent 736、scene_transition_analyzer.py 205、`api/routes/world_structure/rebuild.py` 709、topology_metrics.py 252、eval_dashboard.py 281）**不在冻结范围内**。所以「15,957 行里约 1 万行是功能链」这个说法不成立 —— 是「冻结区 7,977 行 + 冻结区外 2,183 行」共同组成了这条链。
2. **这条链有三套并存实现**（v1 路由 / v2 路由 / 分析完成自动跑），正是项目长期 parity 漂移的源头；它还**在主分析循环里逐章条件调用 LLM**（前 5 章每章必调 + 每 20 章 + 若干条件）。
3. 因此存在一个 **「无代码级可见损失」的切法**：砍掉这 10,160 行，**地图三视图（地图 / 列表 / 轨迹）与百科层级零变化**，前端只需去掉 2 个按钮。这比 ADR 设想的"全归档"代价小得多。
   ⟪订正⟫ 「零可见损失」是**代码路径**层面的结论（三视图数据源 `fetchMapData` → `map.py`/`map_layout_service`/`geo_resolver`/`layout.py` 全部保留，已实测基线：书 96 地图 200/113KB/61 地点、书 69 200/171KB/81 地点）；但它**不代表对作者本人也零感知**：① 前端确实少 2 个入口（「智能重绘」按钮 + 「编辑层级」编辑器）；② 新书不再走 LLM 逐章判 tier/icon（改由保留下来的 175 行确定性规则兜底）；③ 新书的地点 parent 会退回抽取口径，据本稿 F4 该口径与 ws 口径在书 96 相差 3%、书 69 相差 25%。见 §12。

---

## 1. 冻结区是什么

ADR-0002 冻结的 6 个模块，职责是**从正文推断地点的层级树（谁在谁里面）并把地点摆到地图上（布局求解）**：

```
输入：抽取出的地点 + 空间关系
过程：6 个 GeoSkill（tier → votes → prior → edmonds 最优树 → suffix 归一 → consolidate 合并）
      + 约束求解器求坐标（map_layout_service，含 1298 行的 ConstraintSolver）
输出：WorldStructure.location_parents（层级）+ location_tiers/icons/layer_map + 图层坐标
```

| 模块 | 行数 |
|---|---:|
| `services/map_layout_service/` | 4,322 |
| `services/geo_skills/` | 3,378 |
| `services/world_structure_agent/` | 3,167 |
| `services/geo_resolver/` | 1,878 |
| `services/hierarchy_consolidator/` | 1,432 |
| `services/visualization_service/map.py` | 1,429 |
| `services/visualization_service/layout.py` | 351 |
| **冻结区合计** | **15,957** |

（引擎总计 **42,602 行 / 215 文件**，冻结区占 **37.4%** —— 第二方已用稿件自带命令逐项复现 ✅。）

⟪订正：一处计数口径提示⟫ 上述数字混用了两种口径：`wc -l` 只数换行符，而引擎内有 **13 个文件缺结尾换行**
（如 `world_structure_agent/agent.py`、`spatial_completion_agent/agent.py`）。因此
`world_structure_agent` 是 3,167（含末行）还是 3,166（`wc -l`）、`spatial_completion_agent` 是 736 还是 737，
取决于口径；**同一口径下不可能同时得到 15,957 与 §5.1 的 10,160**（分别为 15,956 / 10,159）。
差 1 行不影响任何结论，但复现时会撞上，故在此说明。

---

## 2. 本次核实的 8 条事实（每条可独立复现）

| # | 结论 | 复现命令 / 证据位置 |
|---|---|---|
| F1 | 冻结区的**计算**与**数据结构**是两回事：`db/world_structure_store.py`、`models/world_structure.py`、ORM、DB 表**都不在冻结区** | `grep -n "^from\|^import" analysis_engine/src/db/world_structure_store.py` → `shared.models.analyzer` + `src.models.world_structure` ⟪订正：**另有 `sqlalchemy` 与 `src.db.database`**（稿件漏列），该文件实测 **233 行**，仍不在冻结区⟫（`models/world_structure.py` 确是 143 行纯 pydantic ✅） |
| F2 | 冻结区产出的字段，**`app/`（主应用）一次都没读** | `grep -rn "location_parents" --include="*.py" app` → 空 |
| F3 | 只有 **4 个非冻结消费者**，且**全部已做空值保护**（`if ws:` / `try/except`） | `entity_aggregator/location.py:110`、`entity_aggregator/person.py:311`、`encyclopedia_service.py:327`、`extraction/context_summary_builder/world.py:349` |
| F4 | 抽取阶段**自带** `loc.parent`，覆盖 60~73% 地点；WorldStructure 的 `location_parents` 反而更稀疏（书 96：38 vs 10） | 见 §7 / 附 A 的探针脚本 `probe_hierarchy_diff.py` ⟪订正：原写「§6 的 `probe-diff.py`」，该文件名不存在⟫ 输出 |
| F5 | `world_structure_agent.process_chapter` **在主分析循环里逐章执行**且**条件调用 LLM** | `analysis_service/pipeline.py:412`（调用 412-414，外包 try/except 411-420）；触发条件见 `world_structure_agent/llm_ops.py:52-93` ⟪订正：原写 52-97⟫（五条件实测全对：`chapter_num<=5` / `region_division` / `layer_transition` 且目标 layer 不存在 / 宏观地理后缀 ≥2 / `chapter_num%20==0`） |
| F6 | `visualization_service/map.py` **硬 import** `geo_resolver` / `map_layout_service` / `world_structure_agent` → **几何区不可分割** | `grep -n "^from src" visualization_service/map.py`（第 18/22/36 行）✅（36 行为 `WorldStructureAgent`） |
| F7 | 前端 `WorldHubPage`（1,375 行）**唯一数据源是 `fetchMapData`**，地图/列表/轨迹**三视图全部渲染 `mapData`** | `WorldHubPage.tsx:199-200` 是唯一的数据获取调用 ✅；`mapData` 在文件中出现 **45 次** ⟪订正：原写 43⟫ |
| F8 | 冻结区的**最大上帝代码全在内部**：`ConstraintSolver` 1298 行、`consolidate_hierarchy` 840 行、`get_map_data` 822 行 | AST 扫描（`ast` 统计函数/类行数，阈值 ≥100 / ≥300） |

### 地图的真实使用数据（埋点）

```
GET /api/analysis/usage/stats?days=30
→ view_map 共 7 次，全部落在 09-15(4) / 09-16(3)
```

⚠️ ⟪订正：这句是未经证实的推断，且与上位文档冲突⟫ 原写「这 7 次是 AI 自己改世界工作台时打开的，**作者从未主动用过地图**」。
第二方实测：数据本身**逐字属实**（打真接口复现 `view_map` = 7，09-15(4) / 09-16(3)）；
但该数据**既不能证明「用过」、也不能证明「没用过」**，而 `ADR-0002 §0` 两处记载的恰好相反：
「**作者本人在世界观工作台正常使用地图**」「作者本人 2026-09-04 反馈：地图与世界观视图在日常使用中」。
把「没证据说明用过」写成「从未用过」，等于用一个有已知偏差的指标去覆盖 ADR 里的一手反馈 —— 见 §12。
但需注意 **F9（埋点偏差，尚未修）**：`WorldHubPage` 的默认视图是 `map`（`WorldHubPage.tsx:112 useState<ViewMode>("map")`），而 `view_map` 埋点接在「地图视图首次显示」上（`WorldHubPage.tsx:261-266`：`if (view !== "map" || mapTrackedRef.current) return`，页面级只报一次）→ **每次打开世界工作台都算一次 `view_map`**，这个数会系统性虚高。要评估 ADR 解冻条件①必须先修它。（另：近 30 天该接口总共只有 10 条事件，样本量本身也不足以支撑任何结论。）

---

## 3. 关键结构发现：冻结区内部有一条「可切缝」

把冻结区的**外部引用**全部展开后，它自然分成两半：

```
                ┌───────────────── 可切掉（约 10,400 行）─────────────────┐
  正文 ──► 抽取 ──► geo_skills(6 Skill) ──► hierarchy_consolidator
                │         ▲                        │
                │   world_structure_agent ─────────┤
                │   （逐章信号扫描 + 条件 LLM）      ▼
                │   spatial_completion_agent ──► WorldStructure.location_parents
                │                                      │
                └──────────────────────────────────────┘
                                                       │
                ┌────────── 必须保留（约 7,980 行）──────▼──────────┐
                │  geo_resolver ──► map_layout_service ──► layout.py │
                │                                  ──► map.py（渲染数据）│
                └────────────────────────────────────────────────────┘
                                        │
                              GET /novels/{id}/map  ──► WorldHubPage（3 视图）
```

**切缝在哪**：`map.py` 只需要 `world_structure_agent` 的 **两个纯函数**：

```python
# visualization_service/map.py:818-829
_agent = WorldStructureAgent.__new__(WorldStructureAgent)
_agent.structure = ws
tier = _agent._classify_tier(name, loc_type, parent, level, llm_tier=...)
icon = WorldStructureAgent._classify_icon(name, loc_type)
```

这两个函数定义在 `world_structure_agent/scan_heuristic.py` 的 **408 行（119 行，即 408-526）** 与 **544 行（56 行，即 544-599）** —— 共 **175 行、无 LLM、无网络、无 DB**。抽成一个独立小模块（如 `services/geo_tiering.py`）即可让整条 `world_structure_agent` 脱离地图读路径。

⟪订正：第二方实测该断言**成立**，但「两个纯函数」的说法要收窄⟫ 两处行数精确复现（119 + 56 = 175）；通读 408-599 确认无 LLM / 网络 / DB 调用，只读**模块级常量表**（`_NAME_SUFFIX_TIER` / `_ADMIN_TIER_MAP` / `_PRC_PROVINCES` 等）与**实例状态 `self.structure`**：
- `_classify_tier` 是**实例方法**，第 426 行 `assert self.structure is not None`、第 463 行读 `self.structure.novel_genre_hint`、Layer 3 读 `self.structure.type_hierarchy`；`map.py:819` 那句 `_agent.structure = ws` 就是喂这个状态。
- 所以抽取后签名应显式收成 `_classify_tier(structure, name, loc_type, parent, level, llm_tier)`，**不是零状态纯函数** —— 但把 `structure` 作参数传入即可，不构成 A 档的障碍。

> **这是 A 档能成立的全部前提。** 若这条不成立，A 档就退化成 B 档。（✅ 前提成立）

---

## 4. 三档方案对比

| | **A 档：拆重建链、保地图** | **B 档：全量归档** | **C 档：只做零风险项** |
|---|---|---|---|
| 归档行数 | ≈ **10,160** ⟪订正：原写 ≈10,400⟫（引擎 42,602 → **32,442**，原写 32.2K；且其中仅 7,977 属 ADR 冻结区） | ≈ **18,486**（→ 24,116，原写 24.1K） | 0 |
| 消灭的上帝代码 | `consolidate_hierarchy`(840) | 再 + `ConstraintSolver`(1298)、`get_map_data`(822) | 无 |
| 消灭的重复实现 | ✅ v1 / v2 / auto 三套 → 0 | ✅ 同 A | ❌ 三套仍在 |
| 分析耗时/成本 | ✅ 每章少一次条件 LLM + 分析尾少 **1** 次 LLM ⟪订正⟫ | ✅ 同 A | ❌ 不变 |
| 地图三视图 | ✅ **完全保留** | ❌ 整页失去数据源，需重写 | ✅ 保留 |
| 前端改动 | **小**：world.ts 部分裁剪 + 去掉 2 个按钮 + 删编辑器组件 | **大**：重写 `WorldHubPage` 数据源（改走百科层级接口），世界工作台 3 视图 → 1 视图 | 无 |
| 百科地点层级 | ✅ **零变化**（数据仍在表里，读取路径不变） | ⚠️ 需改的更多（见 §6.3） | ✅ 不变 |
| 可逆性 | git mv 移出即恢复 | 同 | — |
| 风险 | 低（有 §8 验证方案） | 中（前端回归需截图验证） | 极低 |

⟪订正：LLM 账 ⟫ 原稿称分析尾可省「2~3 次 LLM 投票（scene_votes / review_votes）」，实测**不成立**：
`scene_votes` 由 `SceneTransitionAnalyzer` 产出，该文件头自述 *"Pure algorithmic analysis — zero LLM cost"*，
`pipeline.py:678` 的注释同样是 *"pure algorithm, zero LLM cost"*；`pipeline.py:670-725` 这块（实测块体 671-724）
里真正的 LLM 调用**只有 1 次** `LocationHierarchyReviewer.review()`（693-701，且受 `orphan_count >= 3` 门控、60s 超时）。
**归档的真实成本收益**：每章省一次条件调用（前 5 章必调）+ 分析尾偶尔 1 次 —— 仍然划算，但别按「2~3 次」去估算。

**推荐 A 档。** 理由：它拿走了这条链的**全部痛点**（三套重复、每章烧 LLM、840 行上帝函数、ADL 执行机制的维护负担），而**不损失任何用户可见功能**。B 档多出来的收益（再省 8,000 行 + 两个上帝函数）需要付出「重写一个 1,375 行页面」的代价，且该页面的两个视图（地图/轨迹）是纯视觉产物、无数据价值 —— **建议留到确认地图真的永不使用之后再做**。

---

## 5. A 档详细改动清单

### 5.1 移出主树（归档；建议 `git mv` 到 `archive/geo-hierarchy-chain/`，不进 Python 路径）

| 文件 / 目录 | 行数 | 外部使用者（除冻结区自身） | 备注 |
|---|---:|---|---|
| `analysis_engine/src/services/geo_skills/` | 3,378 | `routes.py:405,441,450,451`、`post_analysis.py:91` | 全是重建端点与自动重建 |
| `analysis_engine/src/services/world_structure_agent/` | 3,167 | `routes.py:95,113`、`pipeline.py:24`、`map.py:36` | **先把 175 行分类函数抽走**（§3） |
| `analysis_engine/src/services/hierarchy_consolidator/` | 1,432 | `routes.py`(经 rebuild)、`pipeline.py:22`、`world_structure_agent/_context.py:49` | 840 行上帝函数在此 |
| `analysis_engine/src/services/spatial_completion_agent/` | 736 | 仅 `routes.py:298`、`post_analysis.py:59` | |
| `analysis_engine/src/services/scene_transition_analyzer.py` | 205 | 仅 `rebuild.py:323`、`pipeline.py:679` | 重建链专用 |
| `analysis_engine/src/api/routes/world_structure/rebuild.py` | 709 | 仅经 `routes.py:68` 程序化注册 | v1 重建 |
| `analysis_engine/src/utils/topology_metrics.py` | 252 | `routes.py:338`、`eval_dashboard.py:24` | 评测用 |
| `analysis_engine/src/utils/eval_dashboard.py` | 281 | 仅评测 | 同上（可留，见 §11-Q4） |
| **小计** | **10,160** | | |

### 5.2 就地修改（不删文件的接线）

| 文件 | 位置 | 要改什么 |
|---|---|---|
| `services/visualization_service/map.py` | 36 / 811 / 818 / 829 | 把 `WorldStructureAgent` 换成新的 `geo_tiering` 模块（§3） |
| `services/analysis_service/pipeline.py` | 22、24、39-55、160-170、227、258、329-334、412-418、601-606、**670-725**、834-839 | 见下方展开 |
| `services/analysis_service/post_analysis.py` | 22-132 全部 | 删 `_mark_spatial_completion_done` / `_auto_spatial_completion` / `_auto_rebuild_hierarchy` 三个方法；`PostAnalysisMixin` 若空壳则一并删 |
| `api/routes/world_structure/routes.py` | 71-262、281-326、328-386、388-436、438-455、68 | 删 6 个端点：`/apply-hierarchy-changes`、`/spatial-completion`、`/topology-metrics`、`/rebuild-hierarchy-v2`、`/hierarchy-versions`、`/hierarchy-rollback`，以及程序化注册行 |
| `app/main.py` | 322 | `_an_world_structure.router` **保留**（overrides / GET 仍可能留，见 §11-Q2） |
| `app/core/startup_selfcheck.py` | **112、114** ⟪订正⟫ | ⟪订正：原稿点名的 `_GEO_SKILLS_DIR`(38) / `_defined_geoskills`(58-76) / `_check_geoskill_wiring`(129-161) **点错了目标** —— 这三项在目录缺失时会**静默 PASS**：`_iter_py` 对不存在的目录直接 `return`（空生成器）→ `_defined_geoskills()` 返回 `{}` → orphans 为空 → 该检查通过。**真正会报红的是没被点名的 `_check_engine_importable`**：第 112 行 import `src.services.geo_skills.orchestrator`、第 114 行 import `src.services.world_structure_agent`。且该自检"不抛异常、不阻断启动"（274-279），后果是**启动日志留一条红**而非起不来。必须改的是 112/114 两行。 |

**`pipeline.py` 的具体接线（逐段）**

| 行段 | 现在做什么 | 归档后 |
|---|---|---|
| 22 | `import consolidate_hierarchy` | 删 |
| 24 | `import WorldStructureAgent` | 删 |
| 39-55 | 把 `world_agent.structure.location_parents/tiers` 注入**预取上下文** | 改为直接 `world_structure_store.load()` 读（或传 `None`）—— **此处是唯一有功能语义的接线，不能简单删** |
| 160-170 | 初始化 agent + 取 `novel_genre_hint` | 改为 `world_structure_store.load()` 取 genre hint（`person.py:311` 已是这么做的，可对齐） |
| 227 / 258 | 传 `world_agent` 给预取协程 | 随 39-55 一起改签名 |
| 329-334 / 601-606 | 逐章抽取时注入 parents/tiers | 同 39-55 |
| 412-418 | `await world_agent.process_chapter(...)` | **删**（省掉逐章 LLM） |
| 670-725 | 分析尾：`SceneTransitionAnalyzer` + 两次 LLM 投票（scene_votes / review_votes）+ `_resolve_parents()` + `consolidate_hierarchy()` + `world_structure_store.save()` | **整块删**（省掉分析尾 2~3 次 LLM） |
| 834-839 | `asyncio.create_task(self._auto_spatial_completion(...))` | 删 |

### 5.3 必须**保留**（地图读路径 + 数据层）

| 保留项 | 行数 | 为什么 |
|---|---:|---|
| `services/map_layout_service/` | 4,322 | `map.py` / `layout.py` 直接依赖 |
| `services/geo_resolver/` | 1,878 | `map.py` 直接依赖 |
| `services/visualization_service/{map,layout}.py` | 1,780 | 地图数据本体 |
| `db/world_structure_store.py` | — | 薄 DB 层，**不在冻结区**；4 个消费者靠它读数据 |
| `db/world_structure_override_store.py` | — | `layout.py:_load_user_overrides` 用它（地图要尊重用户的图层手动覆盖，表里现有 **16 行**） |
| `models/world_structure.py` + ORM + DB 表 | 143 | 数据保留 |
| `api/routes/map.py` | 106 | 地图数据端点 |

### 5.4 前端改动（A 档）

| 文件 | 行数 | 动作 |
|---|---:|---|
| `analysis/api/client/world.ts` | 176 | **部分删** ⟪订正：原稿函数名 3/5 不存在，按实测导出名重列⟫：删 `rebuildHierarchy`(**65**-97，原写 72)、`spatialCompletion`(**98**-126，原名写成了不存在的 `runSpatialCompletion`)、`fetchWorldStructure`(**34**，原名写成了不存在的 `getWorldStructure`) + overrides CRUD（**40** `fetchWorldStructureOverrides` / **46** `saveWorldStructureOverrides` / **56** `deleteWorldStructureOverride`）；**保留** `fetchMapData`(**21** ✅)、`saveLocationOverride`(**127**) / `saveGeoLocationOverride`(**140**) ⟪订正：原稿 Q3 问的 `updateLocationLayoutOverride`(134,147) **这个函数不存在**，那两行就是 `saveLocationOverride`/`saveGeoLocationOverride` —— 它们写的是**地图图层人工覆盖**（`analyzer_map_user_overrides` 现库 16 行），与重建链无关，必须留⟫、以及 `fetchGraphData`(13) / `fetchTimelineData`(153) / `fetchFactionsData`(161) / `fetchLocationSpatialSummary`(171)（关系图/时间线/势力，非冻结区） |
| `analysis/api/client/index.ts` | 16 | 第 10 行 `export * from "./world"` 保留（barrel 仍有效） |
| `analysis/components/visualization/WorldStructureEditor.tsx` | 328 | 删（现挂载于 `WorldHubPage.tsx:1272`，import 在 40 行） |
| `analysis/components/visualization/worldStructureEditor/`（7 文件） | 877 | 删 |
| `analysis/pages/WorldHubPage.tsx` | 1,375 | **改**：去掉编辑器入口（1272）+ 「智能重绘」按钮（**701**，流程 583-602：`rebuildHierarchy`→`spatialCompletion` 一次点击串两个调用）+ `RebuildProgressDialog` 引用，其余**不动**。⟪订正：真正有前端消费者的只有 `/rebuild-hierarchy-v2` 与 `/spatial-completion` 两条，其余 5 个端点（`apply-hierarchy-changes` / `topology-metrics` / `hierarchy-versions` / `hierarchy-rollback` / v1 `rebuild-hierarchy`）**全前端零调用**，属死端点——删它们无需任何前端配合⟫ |
| `analysis/pages/mapPage/RebuildProgressDialog.tsx` | 67 | 删 |
| 地图渲染（`NovelMap*.tsx`、`novelMap/*`、`lib/mapRenderer/*`、`lib/labelAnnealing.ts`、`mapPage/{exportMap,legend}`） | ≈ 4,876 | **全部保留** |

**前端可见变化**：世界工作台少两个按钮（智能重绘 / 编辑层级），三视图与地图渲染**不变**。

### 5.5 B 档额外内容（若选全量）

| 额外归档 | 行数 |
|---|---:|
| `services/map_layout_service/` | 4,322 |
| `services/geo_resolver/` | 1,878 |
| `services/visualization_service/{map,layout}.py` | 1,780 |
| `api/routes/map.py` | 106 |
| 前端地图渲染全家桶（见 5.4 末行） | ≈ 4,876 |
| **额外小计** | **≈ 12,960** |

且必须**重写** `WorldHubPage.tsx`：把唯一数据源从 `fetchMapData` 换成百科层级接口（`GET /encyclopedia?sort_by=hierarchy`，**非冻结**），并删除地图/轨迹两个视图（约 700-900 行改动）。**这是 B 档的主要成本与风险。**

---

## 6. 数据库与数据

### 6.1 表清单（A 档**全部保留**，只删代码不删表）

⟪订正：行数已用只读 SQL 实测复现，**五个数全部一致** ✅；但字段位置需澄清⟫
`location_parents` **不是一个列**：`analyzer_world_structures` 的列只有
`novel_id / structure_json / source_chapters / created_at / updated_at`，
层级与 tier/icon 都装在 **`structure_json`（jsonb）** 里的 `location_parents` / `location_tiers` / `location_icons` 键下。
所以「数据仍在表里」的说法成立，但凡是要写 SQL/迁移的地方别按列名去找。

| 表 | 行数 | 归档后谁读 |
|---|---:|---|
| `analyzer_world_structures` | 17 ✅ | `location.py` / `person.py` / `encyclopedia_service.py` / `context_summary_builder/world.py`（4 个消费者，全部保留） |
| `analyzer_layer_layouts` | 307 ✅ | `visualization_service/layout.py`（地图层坐标，保留） |
| `analyzer_map_user_overrides` | 16 ✅ | `layout.py:_load_user_overrides`（保留） |
| `analyzer_world_structure_overrides` | **0** ✅ | 归档后无读取方（A 档删了 overrides CRUD）→ 表可留，代码可删 |
| `analyzer_entity_overrides` | 1 ✅ | 不属冻结区 |

**覆盖率实测（决定「影响谁」的关键）**：库中共 **25 本书**、`analyzer_world_structures` **17 行**，
其中能与现行 `stories` 对上的 **12 本**（另 5 行 `novel_id` 是 UUID，对不上任何 story，属旧数据模型的遗留行）。
也就是说 **13/25 本书本来就完全没有这份数据、今天就在走抽取兜底路径** —— 归档不会让它们的表现发生变化。
有数据的 12 本中新书反而很薄：书 96 → 10 条 parents、书 97 → 0 条、书 99 → 4 条（2026-09-18 最后一次写入），
而书 96 的抽取侧覆盖 38 个地点 —— 即近两月新书上这条链的边际贡献已接近零。

### 6.2 行为不变性的关键论证

A 档**不改变**任何一本书的百科/地图数据，因为：

1. 归档的是**算**，不是**存** —— `location_parents` 等数据原样留在 `analyzer_world_structures` 里；
2. `entity_aggregator/location.py` 的读取路径**保持"ws 优先、抽取兜底"**（已改，见 §7）；
3. 新书 / 未跑过重建的书：ws 为空 → 自动退回抽取自带结果（F4：覆盖 60~73%），**不会空白**。

### 6.3 B 档的数据影响

B 档会连带删掉 `/map` 端点，`WorldHubPage` 必须改数据源；且**用户手动图层覆盖（16 行 `analyzer_map_user_overrides`）将失去作用**。

---

## 7. 本次唯一已改动的代码（A 档的前置，已上线验证）

**文件**：`analysis_engine/src/services/entity_aggregator/location.py`
**改动**：把层级读取从「ws 无条件覆盖抽取」改成「ws 优先 + 抽取兜底」，并给 siblings 加抽取反推兜底。

⟪订正：这句把改动说大了。按 `git diff` 逐行核对⟫
旧代码的 parent 分支本来就是「只在 ws 有该地点时才覆盖」——
`if authoritative: parent = authoritative`（**不是**无条件覆盖，`authoritative` 为 None 时保留抽取值），
children 的并集也一直是 `if ws and ws.location_parents` 下做的。
**这次真正新增的行为只有 siblings 兜底**：旧代码 `siblings` 只在 `ws.location_parents` 存在时才算、且被 `try/except` 吞掉 → ws 缺失时**恒为 `[]`**；
新代码先按 ws 算，算不出再从抽取事实反推。
含义：①「现有书零回归」比我原来的说法**更稳**（parent 路径压根没变，不只是"结果一致"）；
② 但要如实说清——新书侧补的是 **siblings**，parent 从来没有丢过，别把收益重复计一遍。

| 情形 | 胜利饭店(96) parent | siblings | 别院(69) parent | siblings |
|---|---|---|---|---|
| 现在（ws 优先） | 五星桥 | 1 | 深城 | 24 |
| 模拟 ws 不存在 | 城里 | **25** | 翡翠湾 | 2 |

- **现有书逐字零回归**（第一行与改动前完全一致）。
- **新书不再丢 siblings**：旧代码在 ws 缺失时 siblings 恒为 `[]`，现在能从抽取反推出 25 个。
- 影响面量化：书 96 有 2/61 个地点（3%）的 parent 在"两种口径"下不同；书 69 有 21/81（25%）。**选 ws 优先 = 与现状一致**。

⚠️ **踩过的坑**：本次验证第一次得出"零差异"的结论是**假象** —— 后端 `--reload` 只监听 `app/` 目录（`app/main.py:21` `reload_dirs=["app"]`），**改 `analysis_engine/` 不会热重载**。必须重启后端才能验证引擎改动。

⟪订正：本稿漏掉了一条对 A 档**有利**的事实⟫ **`map.py` 自己就是 WorldStructure 的写入方**：
`visualization_service/map.py:64`（geo_type 回填）、`:1085`、`:1092` 都调 `world_structure_store.save(novel_id, ws)`，
`layout.py:61` 调 `save_layer_layout`。这两处都在「必须保留」名单里 ——
所以归档重建链之后，新书的地图数据**仍会被地图读取路径自身写回**，不会出现"没有任何写入方"的空档。
（这也是本稿 F1「计算与数据是两回事」的最强证据，但原稿没用上它。）

---

## 8. 验证方案（A 档执行后逐条跑）

**探针脚本已随本稿落仓**：`backend/scripts/geo_archive/`（4 个脚本 + README，均已实测通过）。

| # | 验证项 | 命令 / 方法 | 通过判据 |
|---|---|---|---|
| V1 | 无残留断链 | 归档后全仓 `grep -rn "geo_skills\|hierarchy_consolidator\|world_structure_agent\|spatial_completion_agent" backend/analysis_engine/src backend/app frontend/src` | 命中项全在归档目录内 |
| V2 | 引擎可导入 | 全量 import 引擎入口模块（引擎**不能独立运行**，须经 `app.core.analysis_engine.ensure_analysis_engine_importable()`） | 无 ImportError |
| V3 | 启动自检 | 重启后端，读 `logs/backend.log` 的「启动自检」段 | 剩余检查项全 PASS（已删的 geo 检查不得残留） |
| V4 | 路由注册完备 | `scripts/geo_archive/snapshot_endpoints.py before/after` + `--diff` | 减少数 == **7** ⟪订正：原稿没给数字，"减少数==预期删除的端点集"是循环判据⟫ —— 基线 `/api/analysis` 下共 **91** 个（第二方已打真接口复现 ✅），应消失的 7 条为：`/world-structure/rebuild-hierarchy`（v1，`routes.py:68` 程序化注册）、`/world-structure/rebuild-hierarchy-v2`、`/world-structure/apply-hierarchy-changes`、`/world-structure/spatial-completion`、`/world-structure/topology-metrics`、`/world-structure/hierarchy-versions`、`/world-structure/hierarchy-rollback`；归档后应为 **84**。另 A 档若删 overrides CRUD，还要再减 `/world-structure` 与 `/world-structure/overrides`(+`/{override_id}`) —— 需与 §5.4 一并定稿 |
| V5 | 百科层级不变 | `scripts/geo_archive/probe_api_locations.py before/after` + `diff` | 与归档前**逐字一致** |
| V5b | 降级路径不空 | `scripts/geo_archive/probe_without_ws.py` | parent/siblings 有值（非空、不抛异常） |
| V6 | 地图仍出数据 | `curl "http://127.0.0.1:8000/api/analysis/novels/96/map"` | HTTP 200 且 `locations` 非空。⟪订正：归档前基线第二方已实测落数⟫ 书 96 → 200 / 113,217B / `locations=61` / `layout_mode=constraint`；书 69 → 200 / 171,289B / `locations=81`；书 99（新书、无层级数据）→ 200 / `locations=0`（该书本身就没地点，非归档所致）。**注意 `layout_mode=constraint` 说明布局来自保留的 `map_layout_service`** —— 这条比重绘链更该被验住 |
| V7 | **真跑一次分析** | 用便宜端点（火山 coding plan）对**一本小书**跑完整分析 | 分析成功完成；日志中**不再出现** `geo_skills` / `world_agent` 相关行；耗时/调用数**下降** |
| V8 | 前端不崩 | `npm run build` + 打开 `/hub/:id` 截图 | 三视图正常；无「智能重绘」按钮；控制台无 404 |
| V9 | 回退可用 | 从 `archive/` 移回 + 重启 | 一切复原 |

> **两个踩坑提醒**（都已写进脚本注释）：
> ① 引擎改动**不触发热重载**（`app/main.py:21`），验证前必须重启后端；
> ② OpenAPI schema 在 **`/api/openapi.json`**，不是 `/openapi.json`（根路径 404，见 `app/main.py:142`）。

**V7 是唯一花钱项**：建议先用**最小的一本**（或传超范围 `chapter_start` 做零成本路径验证）确认，再跑完整小书。

---

## 9. 回滚方案

- 归档用 `git mv`（保留历史）→ 回滚 = `git mv` 移回 + 恢复 §5.2 的接线改动。
- 执行前打 tag：`git tag pre-geo-archive-2026-09-19`。
- DB 层**不动**（不删表、不删数据、不加迁移）→ 数据侧零风险。

---

## 10. 请第二方 AI 核对的 7 个判断（可证伪）

| # | 我的判断 | 若不成立，A 档怎么办 |
|---|---|---|
| Q1 | `map.py` 只用到 `world_structure_agent` 的 `_classify_tier`/`_classify_icon`（+ 类型注解/`__new__`），二者共 175 行且无副作用 | 需扩大保留范围，A 档收益下降。<br>⟪第二方裁：**判断成立** ✅（`map.py` 里 `WorldStructureAgent` 只出现在 36 行的 import、811 类型注解、818 `__new__`、822 `_classify_tier`、829 `_classify_icon` 五处；119+56=175 行精确）。但「两纯函数」要收窄——`_classify_tier` 读 `self.structure`（426 assert / 463 `novel_genre_hint` / Layer3 `type_hierarchy`），抽取时需把 structure 显式作参数传入。不影响 A 档成立⟫ |
| Q2 | `get_world_structure` / `overrides` CRUD / `apply_hierarchy_changes` 归档后**无其他消费者**（前端只由 WorldStructureEditor 调用） | 若有其他消费方，A 档前端改动需缩小。<br>⟪第二方裁：**结论成立但归因错** ✅/⟪订正⟫。实测：`apply-hierarchy-changes` 端点前端**零引用**（`applyHierarchyChanges` 在 `WorldHubPage:164` 只出现在注释里，说明 v1 时代的确认框已于 09-15 删除）；`fetchWorldStructure` / overrides CRUD 三个函数**全前端零调用**——是死代码。且 `rebuildHierarchy`/`spatialCompletion` 的调用方是 **`WorldHubPage`（595/598）而非 `WorldStructureEditor`**。所以「无其他消费者」为真，且删起来比原稿说的**更安全**⟫ |
| Q3 | `updateLocationLayoutOverride`（`world.ts:134,147`）**只服务地图**，可保留（它不是重建链） | 若属重建链，一并删。<br>⟪第二方裁：**问题作废**——该函数在仓里不存在⟫。`world.ts` 实测导出为 `saveLocationOverride`(127) / `saveGeoLocationOverride`(140)，写的是地图图层人工覆盖（`analyzer_map_user_overrides`，现库 16 行），**确认保留** ✅ |
| Q4 | `eval_dashboard.py` / `topology_metrics.py` 只服务开发者评测，不影响产品 | 需保留（则 A 档少 533 行） |
| Q5 | `pipeline.py:39-55 / 329-334 / 601-606` 注入 parents/tiers 是**纯增强**（缺失仅降低抽取质量，不破流程） | 若为必需，需改为直读 `world_structure_store`（§5.2 已备此方案） |
| Q6 | `startup_selfcheck` 的 geo 三项检查删掉后，**不需要**替代检查 | 需按装配路径补等效检查。<br>⟪第二方裁：**问题错位**⟫——那三项本来就会静默 PASS（见 §5.2 订正）；真正需要处理的是 `_check_engine_importable` 的 112/114 两行，删或改指向。 |
| Q7 | `WorldHubPage` 除 `fetchMapData` 外**没有第二数据源**（故 A 档前端只需去两个按钮） | 前端改动量重估。<br>⟪第二方裁：**措辞不准，结论仍成立**⟫。实测该页还有 `fetchEncyclopediaEntries(novelId)`（`WorldHubPage.tsx:249`）、`saveLocationOverride`、`saveGeoLocationOverride` 三处调用；但 `entries` 只喂右侧「选中地点详情」面板（343 行 `selectedEntry`），**三视图确实全部渲染 `mapData`** ✅。副作用是**好消息**：B 档若改数据源，百科调用已经在这个页面里了，成本比原稿估的低 |

---

## 11. 未决问题

1. **A 档要不要保留 `/overrides` CRUD？**（0 行数据的 `analyzer_world_structure_overrides` 说明历史上没人用过层级覆盖；但 `analyzer_map_user_overrides` 有 16 行，那是**地图图层**覆盖，与重建链无关，**必须留**。）
2. **`geo_tiering` 抽取模块放哪**：`analysis_engine/src/services/` 下新建，还是并入 `visualization_service/`？
3. **归档目录位置**：仓内 `archive/geo-hierarchy-chain/`（可 grep、可 diff）vs 仓外 vs 单独分支。建议仓内，且**移到 Python 路径之外** —— 这样任何漏改的引用会**在启动时大声失败**，而不是静默降级。
4. **ADR-0002 要不要同批更新？** A 档改变了 ADR 的前提（"冻结 6 模块" → "其中 5 个归档、2 个留下"），且 ADR 决策③「冻结模块文件头加注释标记」**至今零落实**（这是我在冻结区里改了一整天都不知道它被冻结的原因）。建议 A 档执行时**同批补上标记 + 追加 ADR 修订记录**。
   ⟪订正：决策③ 的「零落实」第二方已实测确认 ✅⟫ —— 冻结区 10 个代表文件头原本**无一有冻结/ADR 标记**，全仓唯一提到 ADR-0002 的 `.py` 反而是**非冻结区**的 `entity_aggregator/location.py`。
   **已处理**：2026-09-19 已给 6 个冻结模块的入口文件补上文件头标记（`map_layout_service/__init__.py`、`geo_skills/__init__.py`、`world_structure_agent/__init__.py`、`geo_resolver/__init__.py`、`hierarchy_consolidator/__init__.py`、`visualization_service/{map,layout}.py`，各 +6 行纯注释，已过 `py_compile`、模块 docstring 未受影响）。本条待办降级为「A 档执行时追加 ADR 修订记录」。
5. ⟪新增⟫ **B 档的替身接口参数名写错了**：原稿写 `GET /encyclopedia?sort_by=hierarchy`。实测能力**存在**（`encyclopedia_service.py:340` 判 `sort_by == "hierarchy"`、379 行 `_sort_by_hierarchy`，返回条目已自带 `parent` / `depth`），但**线上参数名是 `sort=`**（前端 `encyclopedia.ts:22` 传的就是 `sort=`），且该端点声明的 query 参数不含 `sort_by`。B 档若照原稿写会拿到默认排序。
6. ⟪新增⟫ **归档前建议先打 tag**：`git tag pre-geo-archive-2026-09-19`（现仓无任何 geo 相关 tag，实测 `git tag | grep -i geo` 为空），§9 说"执行前打 tag"但尚未打。

---

## 12. ⟪新增⟫ 需作者本人裁决的一处冲突：「地图到底谁在用」

**冲突事实**：本稿 §2 断言「作者从未主动用过地图」；而 `ADR-0002 §0` 两处记载相反 ——
「**作者本人在世界观工作台正常使用地图**」「作者本人 2026-09-04 反馈：地图与世界观视图在日常使用中」。
两份文档对同一事实给出相反结论，且**本稿的这一句是它自己「零可见损失」结论的地基**。

**第二方能确认的和不能确认的**：

| 项 | 结论 |
|---|---|
| 埋点数字 `view_map` = 7（09-15 四 / 09-16 三） | ✅ 打真接口逐字复现 |
| 该数字被系统性虚高（进一次工作台就计一次） | ✅ 成立（F9；`WorldHubPage.tsx:261-266` + 默认视图 `map`）。**但这个偏差是双向的：它同样不能证明「用过」** |
| 近 30 天该接口**总共只有 10 条事件** | ✅ 说明样本量本身不足以支撑任何频率结论 |
| 「这 7 次是 AI 改工作台时打开的」 | ❌ 无证据；这是把「没有证据说明用过」写成了「从未用过」 |

**为什么这件事不能含糊**：ADR §3 的决策理由原话是「**无法确认地图功能的真实使用频率**。如果它确实是高频功能，**删掉是决策事故**；如果确认低频，再删不迟。冻结的成本≈0，删除是不可逆的。」—— 也就是说，「频率未知」正是当初选择冻结而非删除的**唯一理由**。

**同时要说公道话（对本稿有利的一面）**：A 档**不删地图本身**。地图三视图的数据链
（`map.py` / `map_layout_service` / `geo_resolver` / `layout.py`）全部保留，`layout_mode=constraint` 仍在，
数据表与读取路径不动 —— 所以即便作者天天用地图，A 档也不会让地图消失或用不了。
A 档真正拿掉的只有：**① 「智能重绘」按钮 ② 「编辑层级」编辑器 ③ 新书的 LLM 逐章 tier/icon 判定 ④ 新书 parent 退回抽取口径**。
ADR 最怕的「不可逆删除」在 A 档里并不成立（§9 `git mv` 可回滚、DB 零改动）。

**因此需要作者回答的只有一句**：

> 你平时在世界观工作台里，会不会点「智能重绘」或用「编辑层级」？
> - **不会** → A 档对你就是零感知，可以按 §5.1/§5.2 施工（记得先按 §5.2 订正改 112/114，并按 §8 V4 预期减 7 条端点）。
> - **会** → A 档要么保留这两个入口（则 §5.1 的归档范围要缩到只砍 v1/auto 两套重复实现 + `consolidate_hierarchy`），要么先补一条替代路径（例如把重建改成离线脚本/CLI），再执行归档。

另：无论选哪条，**F9 埋点应先修**（默认视图改成非 `map`，或把 `view_map` 挪到"用户主动切到地图"上）—— 否则 ADR 解冻条件①永远无法被评估，这次争论下次还会重演。

---

## 附 A：2026-09-19 实测基线（归档前，脚本已落仓）

```
$ backend/.venv/bin/python scripts/geo_archive/snapshot_endpoints.py before
[before] 91 个端点 → scripts/geo_archive/snapshots/endpoints-before.json

$ backend/.venv/bin/python scripts/geo_archive/probe_hierarchy_diff.py
story 96: 地点 61 个 | 抽取有 parent 38 | ws 条目 10
    两种口径一致 59 / 不同 2（3%）
      胜利桥: '五星桥' → '城里'
      胜利饭店: '五星桥' → '城里'
story 69: 地点 81 个 | 抽取有 parent 68 | ws 条目 76
    两种口径一致 60 / 不同 21（25%）
      别院: '深城' → '翡翠湾'
      医院: '市一院' → '深城'
      ...

$ backend/.venv/bin/python scripts/geo_archive/probe_without_ws.py
[无 ws 数据] story 96《胜利饭店》 parent='城里'   siblings 25   ← 旧代码此处恒为 []
[无 ws 数据] story 69《别院》     parent='翡翠湾' siblings 2
[无 ws 数据] story 69《老宅》     parent=None     siblings 0
```

「两种口径不同」= 抽取优先 vs ws 优先 的差异面。**选 ws 优先 = 与现状零回归**（§7 已按此实现）。

## 附 B：本稿所有数字的复现命令

```bash
cd backend/analysis_engine

# 引擎总规模
find . -name "*.py" -not -path "*/__pycache__*" | wc -l
find . -name "*.py" -not -path "*/__pycache__*" -exec cat {} + | wc -l

# 冻结区合计（ADR 口径）
for d in map_layout_service geo_skills world_structure_agent geo_resolver hierarchy_consolidator; do
  printf "%7s  %s\n" "$(find src/services/$d -name '*.py' -exec cat {} + | wc -l | tr -d ' ')" "$d"
done
wc -l src/services/visualization_service/map.py src/services/visualization_service/layout.py

# 冻结区的外部引用（确认切缝）
grep -rnE "map_layout_service|geo_skills|world_structure_agent|geo_resolver|hierarchy_consolidator" \
  --include="*.py" src ../app | grep -v __pycache__ \
  | grep -vE "src/services/(map_layout_service|geo_skills|world_structure_agent|geo_resolver|hierarchy_consolidator)/"

# 上帝代码清单（AST）
#   见会话中 ast 扫描脚本：函数 ≥100 行 / 类 ≥300 行
```
