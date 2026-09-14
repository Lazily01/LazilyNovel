# 建书路径统一与信息架构评审

> 评审人：gstack-product-reviewer ｜ 只读调查，未改动任何代码
> 证据格式：`文件:行号`

## 一句话结论

**既有分析有一半是对的、一半是错的。**「向导/市场已统一」在**后端**成立（同走 `/ai/apply-outline` → `create_story_from_outline` + `spawn_post_bootstrap`），但在**前端**不成立——市场拍板页是**直连** `applyOutline`，压根没走 `GenWizardModal`。更重要的是：导入路径真正的缺口**不是** `spawn_post_bootstrap`，而是**一个 CraftDoc 都没建**（确认表/角色DNA/情绪节拍表），这才是「导入的书长得不一样」用户可见的根因。`spawn_post_bootstrap` 不带导入，我认为是**有意且正确**的，有文档明证。而 12 个分析页里，真正重叠的只有 **1 组**，其余是**名字像、职责不同**——但也确实有 **4 条孤儿路由**没人进得去。

---

## 一、建书四路径现状核实（含对既有分析的更正）

实际是 **5 条**写书入库路径，不是 4 条：

| # | 路径 | 后端入口 | 前端入口 | 统一管线？ |
|---|------|---------|---------|-----------|
| 1 | 一句话向导 | `ai.py:760` `POST /ai/apply-outline` | `App.tsx:205 handleOutlineConfirm` ← `GenWizardModal` | ✅ 全量 |
| 2 | 市场扫榜拍板 | 同 #1（`ai.py:777`） | `MarketFlow.tsx:1291 applyOutline`（**不经 GenWizardModal**） | ✅ 全量 |
| 3 | 导入整本小说 | `import_novel.py:43/75` → `_import_chapters` | 导入弹窗 `import-novel` | ❌ 自实现 |
| 4 | 空白手建 | `stories/crud.py:32 POST ""` | `stories.ts:70 createStory` | ❌ 不涉蓝图 |
| 5 | 短剧 | `script_writing.py:145 POST /api/scripts` | `scriptWriting.ts:27 createScript` | 独立产品线，不动 |

### ✅ 核实为真的部分

1. `story_bootstrap.py` 只有两个公开函数：`create_story_from_outline`（`:93` 同步落库）与 `spawn_post_bootstrap`（`:276` 后台补全）。
2. `spawn_post_bootstrap` 恰好做 3 件事，且**全库只有 2 个调用点**：
   - 步骤定义 `story_bootstrap.py:301`：`["blueprint_full","complete_chapters","graph_seed"]`
   - `.py:310-347` 完整蓝图 LLM；`:349-359` 卷纲/章纲补全；`:361-373` 图谱种子（`seed_bible_to_graph`）
   - 调用点：`market.py:305`、`ai.py:793`。**导入路径零调用**——grep 全仓确认，属实。
3. `import_novel.py` 确实自建 Story/卷/章（`:253` `:310` `:341`），并用 `blueprint_from_materials` 落蓝图骨架（`:376-383`），确实只共用底层。
4. 死代码属实：`frontend/src/lib/api/market.ts:121 createStoryFromCandidate` 全仓**零调用**（只有自身定义）；`market.py:254 POST /create-story` 无前端调用点。

### ❌ 需要更正的既有分析

**更正 1（事实错误）：** 「扫榜候选拍板改为预填一句话向导走 GenWizardModal」——**代码不是这样**。
- `App.tsx:388-395` 传给 `MarketFlow` 的只有 `onOpenApiKey` / `onBuilt`，**没有 `onOpenGenWrite`**；`setGenWizard` 只挂在 `HomeV2`(`App.tsx:330`) 与 `WriteHubPage`(`:348`)。
- `MarketFlow.tsx:1286 handleEnterStory` → `:1291 applyOutline(...)` **直连**。
- `App.tsx:384` 的注释与 `market.py:261` 的 docstring 描述的是**意图**，代码已换成「拍板页内直建」。结论：**后端统一为真，前端统一为假**（两者殊途同归到同一端点，效果上等价，但「已统一」的表述会误导后续重构）。

**更正 2（更严重的漏判）：** 真正造成「导入的书长得不一样」的是 **CraftDoc 缺失**，不是 `spawn_post_bootstrap`。
`create_story_from_outline` 无条件写 3 个 CraftDoc：确认表（`story_bootstrap.py:232`）、角色DNA + 情绪节拍表（`:253-262`）。
`import_novel.py` 全文**没有任何 CraftDoc 写入**。
而世界观前端正是靠 CraftDoc 渲染：`analysis/lib/planningAssets.tsx:1-11` 明确「创作材料：`/api/stories/{id}/craft/{kind}`（dna/beats/confirmation）」，被 `OverviewPage` / `ChapterMapPage` / `EncyclopediaPage` / `ForeshadowingPage` 共用。`ChapterMapPage` 的「卷级卡」直接读情绪节拍表「## 第X卷」段（`ChapterMapPage.tsx:5`）。
→ **导入的书打开「大纲规划」页，卷级卡/节拍全空**。这是可复现的用户可见缺陷。

---

## 二、「导入不调 spawn_post_bootstrap」是 bug 还是有意？

**判定：有意，且有文档明证；但它连带暴露了上面更正 2 的真缺口。** 不做无证据的意图猜测——证据在这里：

`story_bootstrap.py:17` 模块 docstring 白纸黑字：`"导入小说 走各自专用链路（不上本服务，规划由作者提供）"`。这是上一轮作者写下的设计决定，不是我的推断。

分三步逐一判定「该不该给导入路径」：

| 补全步骤 | 该给导入吗 | 理由 |
|---|---|---|
| ① 完整蓝图 LLM（`parse_blueprint_materials`） | **不该** | 导入的书已有全文，再用 LLM 从「极简 bible + 卷章名」重编 acts/beats/伏笔计划，是**基于贫信息反推已存在的内容**，只会和正文冲突，白烧 ~10k token |
| ② 卷纲/章纲补全 LLM（`complete_missing_chapters`） | **不该** | 它判定信号是「章纲缺失」（`blueprint_service_addon.py:64-70`）。导入书章纲本来就空 → 必触发。但「章纲」对已写完的章节毫无意义（正文就是章纲），是纯浪费 |
| ③ 图谱种子（`seed_bible_to_graph`） | **不该——但导入有更好的替代** | 导入路径已走 `memory_facts.start_fact_extraction`（`import_novel.py:402`）**从真实全文抽事实**，质量远高于从 bible 播种。且受 `build_graph` 开关控制（`:389`），比向导路径更克制 |

**所以：不调 `spawn_post_bootstrap` 是对的。** 既有分析把「不调」定性为 bug、并建议「4 条路都调」，方向反了——那会**给导入的书白加两个 LLM 步骤并可能污染蓝图**。

**但「有意」不等于「没问题」。** 导入真正缺的是**零 LLM 的确定性资产**，且这些恰恰是向导路径无条件给的：
- CraftDoc 确认表 / 角色DNA / 情绪节拍表（前端 4 个页面在读）

---

## 三、bootstrap_story 统一方案

**我对既有建议「抽 bootstrap_story(source=...) 把落库+后台补全都收进去」表态：方向对，但要加一个关键约束——补全步骤必须按 source 白名单化，而不是所有 source 跑同一套。** 否则就是把上面第 ① ② 步强加给导入，制造真 bug。

### 建议签名

```python
async def bootstrap_story(
    db, user, cfg, *,
    source: Literal["wizard", "market", "import"],   # 差异化主轴
    title, premise="", genre="", audience_raw="", length_raw="", style_note="",
    outline_vols: list[dict] = [],                   # wizard/market：规划大纲
    chapters_raw: list[dict] | None = None,          # import：已拆章全文
    metadata: dict | None = None,                    # import：卷名/作者等
    bible: dict | None = None,
    dna: str = "", beats: str = "",
    build_graph: bool = False,
) -> tuple[Story, str | None]:   # (story, task_id)
```

### source 差异矩阵（关键：不是「全都一样」）

| 产物 | wizard | market | import |
|---|---|---|---|
| Story/Volume/Chapter | 只建第1章 | 只建第1章 | 全部章节 |
| `story.plots` 大纲树 | 必然 | 必然 | 作者传了才建 |
| AnalysisResult story_bible | 有 | 有 | 有（若传） |
| 蓝图骨架（0 LLM） | ✅ | ✅ | ✅ |
| CraftDoc 确认表 | ✅ | ✅ | **应补 ✅（新）** |
| CraftDoc dna/beats | ✅ | ✅ | **应补 ✅（新，走 LLM 或留空占位）** |
| ① 完整蓝图 LLM | ✅ | ✅ | ❌（有意） |
| ② 卷章补全 LLM | ✅ | ✅ | ❌（有意） |
| ③ 图谱种子 bible | ✅ | ✅ | ❌（改走事实抽取） |
| 事实抽取（全文） | ❌ | ❌ | ✅（`build_graph` 时） |
| TaskManager 可观测 | ✅ | ✅ | 应补（见风险） |

### 编排步骤表（内部）

1. `_persist_story(...)`：落库（三源合一，差异用 `if source == "import"` 分支，不复制实现）
2. `_persist_bible(...)`：圣经
3. `_persist_blueprint_skeleton(...)`：零 LLM 蓝图
4. `_persist_craft_docs(...)`：**确认表 + dna/beats（当前导入缺的，补齐重点）**
5. `_spawn_completion(story_id, source, ...)`：按白名单决定是否跑 ① ② ③

### 文件清单

| 文件 | 改动 |
|---|---|
| `backend/app/services/story_bootstrap.py` | 新增 `bootstrap_story` + `_persist_craft_docs`；`create_story_from_outline`/`spawn_post_bootstrap` 保留为内部实现或薄包装 |
| `backend/app/routers/stories/import_novel.py` | `_import_chapters`（`:219-415`）改调 `bootstrap_story(source="import")`，删自建落库段（`:253-383`），保留拆章与 `_group_chapters_by_volume` |
| `backend/app/routers/ai.py` | `:777-800` 收成 `bootstrap_story(source="wizard")` |
| `backend/app/routers/market.py` | `:290-312` 收成 `bootstrap_story(source="market")` |
| `backend/tests/test_story_bootstrap.py` | 补 source=import 用例（含「不得触发 ①②③」的断言） |

### 迁移风险与回滚点

- **风险 1（最高）**：导入路径改走统一管线时，`import_novel.py` 的元信息兜底逻辑（`:229-248` 标题/简介/作者提取）容易被漏掉 → 书变成「未命名小说」。**回滚点**：`_import_chapters` 保持原函数签名，先做「并联」验证再切。
- **风险 2**：`_INFLIGHT` 是**进程内**去重集合（`story_bootstrap.py:273`），多 worker/重启后失效。单机单进程可接受，但导入路径接入后并发导入会放大该假设。建议改 DB 唯一键。
- **风险 3**：导入的 books 补齐 dna/beats 若走 LLM，会给「只想导入看看」的用户强加 token 成本。**建议 import 的 dna/beats 默认留空 CraftDoc 占位**，由用户在页面点「生成」触发，不自动烧。
- **回滚点**：整个改动只碰上述 4 个 .py，`git revert` 单 commit 即可；无 DB schema 变更，**零迁移风险**。
- **确认既有判断**：`git status --porcelain` 共 42 条在途改动，**`import_novel.py` / `story_bootstrap.py` / `market.py` / `ai.py` 均不在其中**；仅 `frontend/src/App.tsx` 在。→ 后端改造面**干净**，属实。

---

## 四、analysis 12 页面职责核实与合并选项

先破除一个前提：**这些页面并不是「12 个平级页面」**。`AnalysisNav.tsx:39-60` 已把它们归成 **5 组**，且 `AnalysisWorkspace.tsx:45-57` 用 `GroupPage` 的 Tab 把多页并成一页。

| 页面 | 路由 | 数据源（关键差异） | 真实职责 | 重复？ |
|---|---|---|---|---|
| OverviewPage | `/overview` | `fetchOverview` + planningAssets | 总概/进度 | 唯一 |
| EncyclopediaPage | `/encyclopedia` | `fetchEncyclopedia*` + `fetchWorldStructure` | 百科**条目列表**+层级树（cat: person/location/item/**org**/concept） | 唯一 |
| MapPage | `/map`（Tab） | `fetchMapData` + GeoMap + 空间补全 | **地理/空间**可视化 | 唯一 |
| ChapterMapPage | `/chapmap` | `getOutline` + `listChapters` | **全书大纲 × 写作进度**（非空间！） | 唯一 |
| GraphPage | `/graph`（Tab） | `fetchGraphData` + `fetchPersons` | **人物**关系力导向图 | 唯一 |
| FactionsPage | `/factions` | `fetchFactionsData` | **组织/势力**关系图 | **与百科部分重叠** |
| TimelinePage | `/timeline`（Tab） | `fetchTimelineData` | 事件流 + 内嵌 StorylineView | 唯一 |
| StorylineView | 无路由 | props 注入 | TimelinePage 的泳道子视图（`TimelinePage.tsx:19,438`） | 已是组件 |
| ConflictsPage | `/conflicts`（Tab） | `apiFetch /conflicts` | 一致性检查 | 唯一 |
| ForeshadowingPage | `/foreshadowing`（Tab） | `fetchForeshadowing` | 伏笔埋/收 | 唯一 |
| StylePage | `/style` | `extractStyle` | 7维文风画像 | 唯一 |
| AnalysisBookshelf | 书架 | — | 入口 | 唯一 |

### 核实结论

1. **`MapPage` vs `ChapterMapPage` vs `GraphPage` 不是重叠**——三者分别是**空间**、**大纲进度**、**人物关系**，数据源、渲染器、交互全不同。用户的怀疑来自**命名**：`ChapterMapPage` 名字里有 Map 但**毫无地图语义**（`ChapterMapPage.tsx:2` 自述「全书大纲」）。→ 真问题是**命名误导**，不是功能重复。**最小改动：把 `ChapterMapPage` 更名为 `OutlinePlanPage`（路由 `/chapmap` 可保留兼容）**。
2. **这才是真重叠**：`FactionsPage`（组织关系图）与 `EncyclopediaPage`（含 `org` 类目）**同属「组织」这一实体域**。`NovelOverviewCard.tsx:20` 甚至把「组织」统计数跳去 `/factions`，而其余四类（人物/地点/物品/概念）都跳 `/encyclopedia`——**后端分类在前端被硬编码成两条路**。这是**唯一一组值得收口的重叠**。
3. **4 条孤儿路由（无人进得去）**：`/analysis`、`/factions`、`/style`、`/scenes`。
   - `/analysis`（AnalysisPage）**无任何导航入口**；`NovelOverviewCard` 只被它渲染（`AnalysisPage.tsx:510`）→ 连累 `/factions` 也几乎不可达。
   - `/style`、`/scenes` 仅靠 `LabPage` 的 `/world/:id?tab=style|scenes` 直达（`AnalysisWorkspace.tsx:123-127`）。
   - `AnalysisNav.tsx:8-9` 的 docstring 说分 6 组、含「数据（分析控制台）」，但 `NAV_GROUPS`(:39-60) 只有 **5 组且无「数据」组** → **注释与代码漂移**：分析控制台被写进了文档却没进导航。
4. `OutlinePage.tsx` 是**无路由文件**（`AnalysisWorkspace.tsx:60` 注明「已并入…保留文件供复用」），同 StorylineView 一类。

### 补充核实：世界观之外还有一组「作品库双实现」（与设计评审交叉，已核实）

设计师在 `docs/reviews/09-workbench-experience.md` 提出，我独立复核**属实**：

| 入口 | Sidebar key | 视图 | 组件 | 内容 | 缺什么 |
|---|---|---|---|---|---|
| 工作台 | `home`（`Sidebar.tsx:15`） | `home` | `HomeV2.tsx` | Hero 继续写（3D 单本）+ **一句话创作** `CreateBar`(:106) + 创作动态/历史建书 `Feed`(:107) | **无网格书架** |
| 写作 | `write`（`Sidebar.tsx:16`） | `write-hub` | `WriteHubPage.tsx` | 三种稿纸新建 + 导入长篇 + **案卷网格书架** `Bookshelf`(:147) | 无「一句话创作」（长篇），无创作动态 |

- 二者**共用逻辑**（`useStoryShelf.tsx:1-7` 自称「首页与写作页共用同一套书架」）但 **UI 完全两套**（`Book3D`（`HomeV2.tsx:232-266`）vs `ManuscriptFile` 案卷（`Bookshelf.tsx:93-209`）），这正是用户所说「每个页面一套样式」的病灶。
- **对设计师一处细节更正（已被其采纳改稿）**：这两个入口并非「都在 Sidebar 的『写』下」——`Sidebar.tsx:15-16` 是**两个独立项**：「工作台」与「写作」；`App.tsx:179-181` 的 `navigate` 各去各的 view。`App.tsx:300-309` 的 `satisfies Record<View, SidebarKey>` 只是让 `write-hub` 与 `write` **两个 view 高亮同一个**「写作」项，与入口无关。
- **结论不变且更强**：两个独立侧栏入口 → 两个视图 → **两套各自实现的作品库** + 三套样式 token（home-v2.css / write-hub-v2.css / wr2-*）。用户不是「在一个入口里看到两套」，而是「点两个入口看到两个都说自己是工作台的东西」。

#### 关键改写：这不是「两套方案并存」，而是「实现偏离了原设计」（设计师提出，我复核采纳）

证据（**中等强度，非铁证**——是文档注释而非设计稿，但两处独立注释同向趋同）：

| 证据 | 原文 | 与实现的差 |
|---|---|---|
| `useStoryNavigation.ts:5` | `/` = **「首页（书架 + 一句话建书）」** | `home` 渲染的 `HomeV2` **没有书架**；书架跑到了 `/write` |
| `useStoryNavigation.ts:6` | `/write` = 「写作中枢」 | 实际承载了作品库（`Bookshelf`），语义被撑开 |
| `HomeV2.tsx:3-4` | 自述含「一句话创作指令栏 + **书墙** + 写作年历」 | **书墙不存在**（`Feed` 实为「创作动态/历史建书」列表，见 `Feed.tsx:196-255`） |

→ URL 语义层原本就是「一个首页同时干书架和一句话建书」，是 UI 实现把它拆成两个视图两个入口。**这把议题从「要不要新增一次合并」改判为「要不要回填原本的设计意图」**，产品风险显著更低（不引入新概念，只是补齐）。
**我的置信度标注**：`useStoryNavigation.ts:5` 是上表最硬的一条；`HomeV2.tsx:3` 的「书墙」表明该文件注释本身也是**理想态描述**，故这批注释只能证明「意图曾是合并态」，**不能**证明「合并态的形态细节」——形态仍需产品负责人定。

#### 影响面与回滚点（归 08）

- **好消息（比预想更省钱；含对本报告初稿一处自我更正）**：**操作逻辑与弹窗基础设施都已是现成的**。`useStoryShelf.tsx:186-207` 已 return `onEdit / onDelete / onExport / onExportMd / onExportTxt / onCover` 全套 handler。**初稿我误写为「`HomeV2` 只解构了 5 个字段」——实际 `HomeV2.tsx:40` 是 `const shelf = useStoryShelf(...)`，持有整个对象**，只是 `onEdit/onDelete/onExport*/onCover` 这 6 个从未被调用（`HomeV2` 全量用法见 `:51/63/78/95/100/103/104/108/118`）。更进一步：`HomeV2.tsx:118` **已渲染 `{shelf.dialogs}`**，而 `dialogs`（`useStoryShelf.tsx:150-184`）里**已挂载** `NewStoryDialog`(:159)、`ImportNovelDialog`(:165)、`EditTitleModal`(:173)、删除 `ConfirmDialog`(:174) 与封面上传 `<input type=file>`(:152)。
  → 若选 `Book3D` 作合并书架：**唯一真正需要新建的 UI 是「导出三格式」下拉菜单**（可照 `Bookshelf.tsx:168-201` 的 `wr2-menu`）；改名/删除/封面/新建/导入**只需各加一行触发按钮**（`onEdit`/`onDelete`/`onCover` 均已就绪）。
- **功能不对称（取舍要点）**：`Bookshelf` 有「封面 / 重命名 / 导出（含 md・txt 两格式）/ 删除」工具条（`Bookshelf.tsx:148-206`）；`Book3D` 只有点击进入 + `useTilt`（`HomeV2.tsx:232-266`）。若选 `Book3D` 必须补入口，否则**净丢功能**。若选 `Bookshelf`，v4 稿纸卡的小封面取图逻辑（`Bookshelf.tsx:120` `mangaThumbUrl`）可直接复用。
- **改动面**：`App.tsx`（view 判定 + Sidebar 映射，二选一保留）+ 保留方组件（补入口）+ 删弃方组件与其 css；`useStoryNavigation.ts` 的 `View` 枚举与 `VIEW_TO_PATH` 视合并策略决定是否动。
- **风险点**：`useStoryNavigation.ts:35-36` `viewFromPath` 里 `/` → `home`、`/write` → `write-hub`，`:46-55` `VIEW_TO_PATH` 反向映射，**双向耦合**；合并会波及 `/` 这根最基础 URL 的语义（可分享链接）。
- **回滚点（单行灰度）**：`View` 枚举与 `VIEW_TO_PATH` **先不动**，只把 `App.tsx:180` 的 `navigate('home')` 从 `setView('home')` 改为 `setView('write-hub')`，用最短路径验证「合并后用户不迷路」，通过后再删另一套 UI 与 css。目标形态与 v4 视觉见 `09-workbench-experience.md`（其已点名采纳本灰度方案）。

### 合并方案选项（不替用户拍板）

**方案 A（保守 · 只修入口，不动功能）** — 把孤儿路由接回导航：新增「数据」组挂 `/analysis`；「世界设定」组下把 `/factions`/`/style`/`/scenes` 收进对应 `GroupTab`。改动仅 `AnalysisNav.tsx` + 少量 `GroupTab` 定义。
- 影响面：小（1-2 文件）｜风险：低｜代价：12 个页签仍在，认知负担不减。

**方案 B（收敛 · 合并真重叠）** — 在 A 基础上，把「组织」并入**世界设定**：`WORLD_TABS` 增加 `{ key:'factions', label:'组织', component: FactionsPage }`，`/factions` 保留为重定向；同时把 `NovelOverviewCard.tsx:20` 的 `page:'factions'` 改成 `'encyclopedia'`（带 org 筛选），**消灭「同类实体两条路」**。
- 影响面：中（AnalysisNav + AnalysisWorkspace + NovelOverviewCard + 可能 1 个深链）｜风险：中（旧深链 `/factions/:id` 需重定向）｜收益：真正减负。

**方案 C（激进 · 按「作者五问」重构）** — 按 `AnalysisNav.tsx:5-9` 声明的作者心智（人物→世界→线索→创作→数据）重排：`/chartmap`→`创作/大纲规划`（已如此）、`Graph` 与 `Factions` 合成「关系」双模式（人物图 / 组织图 切换）、`Timeline`+`Storyline`+`Conflicts` 合成「剧情」三模式、`Style`+`Scenes` 归「创作」。代价：动 5+ 文件、组件 props 重构。
- 影响面：大｜风险：高（多页联动、tab 状态）｜收益：信息架构彻底自洽。

**我的建议（非拍板）：先 B 后 C。** B 用最小代价消灭唯一真重叠并接回孤儿；C 留到写作引擎重构时一并做。**A 单独做价值不大**——把入口接上只是让用户更快撞见冗余。

---

## 五、死代码处理建议

| 死物 | 证据 | 建议 | 理由 |
|---|---|---|---|
| `market.ts:121 createStoryFromCandidate` + `market.py:254 POST /create-story` | 前端零调用；单机本地应用无「旧客户端」 | **删** | 既有分析已核实。但**注意顺序**：先删前端函数再删端点，避免中途 404；且 `create_story_from_candidate` 是**唯一验证过 `bootstrap_story(source='market')` 契约的旧实现参照**——建议在第三节落地并补齐测试后再删 |
| `graph_seed.py:256 seed_candidate_to_graph`（**本次新发现**） | 全仓零调用（`seed_bible_to_graph` 才有 `story_bootstrap.py:368` 调用） | **删**（或降级为注释存档） | 它是旧市场直建书路径的遗留播种函数，`spawn_post_bootstrap` 改用 `seed_bible_to_graph` 后即成孤儿。留着会造成「哪个才是播种入口」的持续误读 |
| `OutlinePage.tsx`（无路由） | `AnalysisWorkspace.tsx:60` | **保留**，但在文件头加 `@deprecated` 注释指向替代页 | 「保留供复用」是明确意图，功能代码（总概页可能复用片段）删除有回归风险 |
| `genWizard/PrintingView.tsx` + `printing.css` | 全仓 grep 仅自引用（`PrintingView.tsx:10` import css，无任何外部 import）；`GenWizardModal.tsx:28-29` 实际用的是 `ProgressBlock` + `PlanResultView` | **删** | 未跟踪文件、零引用；两套建书进度 UI 并存会让「哪个是当前实现」持续误读。经与设计师对齐：**删改动作由本报告（08）统一提出**（源自设计评审 09 的视觉判定，不重复提删） |

**原则：删「有明确替代且零引用」的；留「声明了复用意图」的但必须标注。** 现在的问题是既没删也没标，纯粹靠人记。

---

## 六、优先级建议

| 优先级 | 事项 | 依据 |
|---|---|---|
| **P0** | 导入路径补 CraftDoc（确认表/DNA/节拍表），dna/beats 默认空占位不自动烧 token | 用户可见缺陷：4 个世界观页面在导入书上大面积空白（更正 2） |
| **P1 · 首位** | **回填原设计：合并「工作台 / 写作」两个作品库入口为一条**（先合入口，再照 v4 重构） | 已改判为「回填原本的设计意图」而非新增（见 §四 关键改写：`useStoryNavigation.ts:5` 定义 `/` 含书架）。**约束：必须在 v4 开工前完成**，否则 v4 落地=第三套作品库。**不升到 P0 的理由**：与 P0 属不同轨道（UI/IA vs 数据完整性），P0 修的是「页面读不到数据」，且 P0 回滚面更干净；两者可并行，不互为阻塞 |
| **P1** | `bootstrap_story(source=...)` 收口 + source 白名单化补全步骤 | 消除「复制实现漂移」的复发土壤；这是唯一能防未来再分叉的做法 |
| **P2** | 方案 B：`/factions` 并入世界观组 + 修 `NovelOverviewCard.tsx:20`；接回 `/analysis` 孤儿路由 | 消灭唯一真重叠 + 让「数据控制台」可见 |
| **P2** | `ChapterMapPage` → `OutlinePlanPage` 更名（路由兼容） | 消除「名字里的 Map」误导，成本极低 |
| **P3** | 删 `createStoryFromCandidate` + `POST /create-story` + `seed_candidate_to_graph` | 需在 P1 之后 |
| **P3** | 修正 `AnalysisNav.tsx:8-9` docstring 与代码的漂移 | 注释是本次误判的源头之一，不修会继续误导下一轮评审 |

---

## 存疑 / 需产品负责人拍板

1. **导入的书要不要「可续写」？** 若要（导入后接着写），则导入路径**需要**一份 foreshadowing/角色状态计划——但正确来源应是**事实抽取结果**，而非 LLM 从 bible 反推。这决定第三节 ① 步骤是否需要一个「import 专用变体」。**这是产品决策，我不替用户定。**
2. **导入时 dna/beats 是自动生成还是留空？**（token 成本 vs 首屏完整度，二选一）
3. **方案 A / B / C 选哪个？**（世界观 12 页）我给的是影响面与风险，不拍板。
4. **作品库合并后保留哪套 UI？**（`Bookshelf` 案卷 功能全 vs `Book3D` 更贴 v4 视觉但需补 5 个入口）——**这是视觉/功能取舍，归设计师与产品负责人**；我只负责「入口/视图/路由怎么收 + 回滚点」。
5. **短剧（`POST /api/scripts`）** — 本次核实为独立产品线、独立创建契约（`script_writing.py:145`），确实可暂不动；但若未来要统一到 `bootstrap_story`，`source="script"` 会成为第 4 类 source，需提前预留。
6. **我对既有一处明确不同意**：不建议「4 条路都调 `spawn_post_bootstrap`」。证据见第二节——那会把两个对导入无意义甚至有害的 LLM 步骤强加给已有全文的书。请以此报告为准。
