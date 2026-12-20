# 过度设计与可砍清单（2026-09-20）· 全部数字都是实测

> 方法：代码行数实测 + 数据库 48 张表的行数普查（**建了从没用过 = 空表**）+ 逐文件核实引用关系。
> 原则：能证明「用过」的留，**建了没用过的**优先砍；不砍承重墙。

## 1. 重量与产出（一句话：11 万行服务 95 章）

| 层 | 行数 |
|---|---|
| 后端 `app`（产品逻辑） | 29,281 |
| 后端 `analysis_engine`（抽取/图谱/地图/百科） | 31,200 |
| 后端 `shared` | 1,637 |
| **后端合计** | **62,118** |
| **前端合计** | **51,298** |

真实产出：**95 章正文**（25 本）、`chapter_revisions` 36、`usage_logs` 136。
→ 约 **1,200 行代码 / 章**。

## 2. 比例失衡（最硬的一条证据）

- **前端**：`analysis`（工作台/档案/地图）**20,578 行 = 40%**；`writePage`（写作）7,234 = **14%**
- **引擎服务层** `services` 17,579 行里，`map_layout_service` 4,328 + `visualization_service` 2,435 + `geo_resolver` 1,884 = **8,647 行 = 49%**
- 前端地图相关 9 个文件 **3,266 行**，其中**三个渲染器并存**：
  `NovelMap.tsx` 919（活）＋ `NovelMapGL.tsx` 394（**无引用**）＋ `GeoMap.tsx` 388（无引用，且 `AnalysisNav.tsx:52` 的注释把 GeoMap 列在已下线清单里）

## 3. 空表 7 张（建了从没用过）

`manga_images`、`manga_jobs`、`foreshadowing_transitions`、`chat_messages`、
`prompt_template_favorites`、`story_asset_groups`、`analyzer_world_structure_overrides`

**最刺眼的一张**：`foreshadowing_transitions` ——
有 ORM 模型（`app/models/foreshadowing.py:10`）、**有前端可调的读接口**（`app/routers/graph.py:192,197`
→ `memory_facts.get_foreshadowing_transitions`），但**全仓没有任何写入方**，前端也没引用它。
**它建在核心功能区（伏笔）里，是个空壳。** 这不是「未使用的代码」，是「一个打开就是空白的功能面」。

## 4. 用了但极少的（行数 ≫ 使用次数）

| 功能 | 规模 | 使用证据 |
|---|---|---|
| 地图/地理链 | 后端 8,647 + 前端 3,266 | `analyzer_map_layouts` **10**、`map_user_overrides` **16** |
| 市场扫榜 MarketFlow | 前端 2,124 + `market_service` 164 + scraper | `analyzer_benchmark_records` **4** |
| 短剧 script 线 | 后端 1,179 + router 531 + `script_quality` 334 | `script_outlines` **1** |
| 漫画 manga | 799 + 前端组件 | 两张表**全空** |
| 百科 encyclopedia | 服务 604 + 681 + 前端 420 | 与世界观/人物工作台重叠 |
| 任务级模型路由 | `user_task_models` **5 行** | 5 个槽位终态全指向同一模型 |
| 创作目标 / 生成任务账本 | `writing_goals` **1**、`generation_jobs` **2** | 各 1~2 次 |

## 5. 死代码（**已逐文件核实，不是启发式**）

- 引擎**未挂载**的 HTTP 路由 ≈ **1,381 行**：`outline_routes` 348、`novels` 294、`entities` 206、
  `entity_overrides` 185、`prescan` 121、`conflicts` 95、`encyclopedia` 77、`chat` 55
- 前端孤儿文件 **1,095 行**：`OutlinePage` 558、`NovelMapGL` 394、`PrintingView` 122、`text.ts` 21
- 合计 ≈ **2,500 行**

### 5.1 我必须承认的错误（方法论）

第一版死代码检测器**错了两次**，报出「13 个文件 7,105 行未使用」——实际只有 ~2,500 行。
原因：漏判 `from x import (\n  a, b\n)` 这种**带括号的多行导入**，
于是差点把 `map_layout_service/regions.py`（**1,065 行，其实活着**，被 `__init__.py:32` 引入）当死代码删掉。
**结论：删代码之前必须逐个文本核实引用，不能信启发式。** 上面 2,500 行是核实过的。

## 6. 处置（三档）

### Tier 1 · 直接删（无产品影响）
1. 引擎 8 个未挂载路由 + 前端 4 个孤儿文件（≈2,500 行）
2. `analyzer_world_structure_overrides` 空表 + overrides 接口 —— **这是我上一轮的判断失误**：
   我把「世界观编辑器」归档了，却留下它的 API 和写权限，等于留了个没有 UI 的写入口。
3. `chat_messages`（与 `ai_messages` 重复的旧表，空）、`prompt_template_favorites`（空）、
   `story_asset_groups`（空 + 前端无引用）
4. 漫画（799 行 + 前端组件 + 两张空表）

### Tier 2 · 建议下线（产品决策，需要你点头）
5. **市场扫榜 MarketFlow**：用了 4 次，方向与「只打磨不扩建」直接冲突
6. **短剧 script 线**：`script_outlines` 1 条，是第二条产品线 + 第二套质量门（维护成本双份）
7. **任务级模型路由**：机制建了、用户不用（5 槽位终态同一模型）→ 砍成「1 激活端点 + 1 可选便宜槽位」
8. **百科**：与世界观/人物工作台功能重叠，合并而不是并行
9. **`foreshadowing_transitions`**：**这不是清理，是决策** ——
   要么接上写入方（伏笔状态流转成为一个真功能），要么连 model + 读接口一起删。空壳留在核心功能区最伤人。

### Tier 3 · 明确不砍（承重墙）
写作链路（`chapter_writer` + `conversation_tools/writing`）、质量门/去 AI 味/文风基准
（`chapter_quality`、`deai_rules`、`style_fingerprint`/`style_baseline`）、蓝图 `blueprint_service`、
抽取与事实链（`analysis_engine` 抽取 + `chapter_facts` + `memory_facts` + `anchors`）、
`text_model`/`llm_endpoints`（可靠性）、导入导出与章节 CRUD。

### 地图：唯一一块「大但不砍」的
8,647 行 + 前端 3,266，是引擎服务层的一半。但：10 个 layout 说明你真用过；它是「世界观」卖点的可见部分；
而且上轮实测它的产出**会错**（`胜利饭店→五星桥`、`深城→翡翠湾`）。
→ **建议降级为「只读投影」**：砍掉重建/编辑/覆盖那一路（`solver` 1325 + `regions` 1065 + 覆盖 API），保留渲染。
理由：作者需要的是「地图别写错」，不是「能修地图」。

## 7. 顺序（我不会跳步）

**先修锚点三缺陷 → 多章复测记忆层 → 用数据决定砍地图/工作台。**

理由：最大的一块「过度设计」不是任何单个功能，而是**分析工作台整体**（前端 40% + 引擎服务层 49%，
服务 95 章）。但它正是那个**未验证的赌注**——在 A/B 复测出结果之前砍掉，就再也没法验证了。

**诚实的话**：砍代码不会让书写得更好，只会让改动更快、让评审更难被骗（我上轮就被
`world_structure_overrides` 骗了，以为那个 overrides 接口还在被用）。收益是认知负担，不是质量。
