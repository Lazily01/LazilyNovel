# 方案：analyzer 前端并入主应用（侧栏保留 + 重构样式 + 桌面端 only）

> 用户诉求：点"设定"不再整页跳 analyzer（左侧栏没了）；analyzer 页面丑，要匹配主应用的样子；别碰移动端。
>
> 原因：analyzer 是独立 SPA（react-router + shadcn/ui + 自己的 store/移动端），主应用用 `window.location.href='/analyzer/'` 整页跳过去，所以侧栏和样式都丢了。

## 核心策略：新写，不搬文件

**不移植 analyzer 的 TSX 文件**（带 `@/` 别名、shadcn、移动端分支、react-router），而是**用主应用的组件和设计系统新写**等价页面，调同一套 `/analyzer/api/*` 后端（已挂载、已验证）。

- 绕开 `@/` 别名（主应用无此别名）。
- 绕开 shadcn（主应用是手写 Tailwind 组件）。
- 绕开移动端（新页面只写桌面布局）。
- 绕开 react-router（主应用是 `View` 状态导航）。
- 顺带解决 analyzer 前端要单独构建 dist 的问题--新页面走主应用 Vite + HMR。

## 架构决定

1. **导航**：`useStoryNavigation.View` 加 `'analyzer'`（书架/列表）和 `'analyzer-detail'`（某本小说详情）。`Sidebar` 的"设定"项改成 `nav.setView('analyzer')`，删掉 `window.location.href='/analyzer/'`。
2. **数据层**：新增 `frontend/src/lib/api/analyzer.ts`，用主应用的 `request()` 调 `/analyzer/api/*`（Vite 已代理 `/analyzer`->8000）。不引 analyzer 的 API client。
3. **样式**：新页面全部用主应用 CSS 变量（`var(--c-surface)`/`var(--c-brand)`/`var(--c-border)` 等），自动适配三皮肤（light/sepia/dark）。参照 HomePage / NovelWritePage 的卡片、间距、字体。
4. **桌面 only**：新页面只写桌面布局，不写 `isMobile` 分支。主应用现有移动端 nav 不动（不是本次范围）。
5. **组件位置**：`frontend/src/components/analyzer/`（新目录，主应用树内）。

## 分阶段

### Phase A：书架 + 分析页（入口流程，轻量）

用户主路径：设定 -> 选小说 -> 分析页 -> 开始分析。这两个页面是列表/表单，无重型依赖，先做。

1. **`lib/api/analyzer.ts`**（Phase A 所需端点）：
   - `listNovels()` -> `GET /analyzer/api/novels`
   - `getNovel(id)` -> `GET /analyzer/api/novels/{id}`
   - `listChapters(id)` -> `GET /analyzer/api/novels/{id}/chapters`
   - `startAnalysis(id, {chapter_start, chapter_end, force})` -> `POST /analyzer/api/novels/{id}/analyze`
   - `getActiveAnalyses()` -> `GET /analyzer/api/analysis/active`
   - `getTask(taskId)` -> `GET /analyzer/api/analysis/{task_id}`（轮询进度）
   - `patchTask(taskId, status)` -> `PATCH /analyzer/api/analysis/{task_id}`（暂停/取消）
   - `estimateAnalysis(id, range)` -> `GET /analyzer/api/novels/{id}/analyze/estimate`（成本预估--后续随云端成本清理改造）

2. **`useStoryNavigation.ts`**：`View` 加 `'analyzer' | 'analyzer-detail'`；加 `analyzerStoryId` 状态 + `enterAnalyzerDetail(storyId)` / `backToAnalyzerList()`。

3. **`App.tsx`**：
   - `navigate('settings')` 改成 `nav.setView('analyzer')`（删 `window.location.href`）。
   - 新增两个 view 分支：`nav.view==='analyzer'` 渲染 `<AnalyzerBookshelf>`（带主应用 Sidebar 壳）；`nav.view==='analyzer-detail'` 渲染 `<AnalyzerDetail>`。

4. **`components/analyzer/AnalyzerBookshelf.tsx`**：
   - 主应用壳（Sidebar + 内容区），顶部标题"设定 / 作品分析"。
   - 故事卡片列表（`listNovels()`）：标题、章节数、分析进度条、最近更新。卡片操作：进入分析。
   - **不搬** analyzer 的上传/导入/备份/排序/搜索过滤（阅读向或非必需），保持极简。搜索框可保留一个简单的。
   - 样式：`var(--c-surface)` 卡片、`var(--c-brand)` 强调、stone 间距。

5. **`components/analyzer/AnalyzerDetail.tsx`**：
   - 主应用壳 + 顶部栏（返回 + 小说标题 + Tab：分析 / 关系图 / 地图 / 时间线 / 百科）。
   - Phase A 只实现"分析"Tab，其余 Tab 占位（点击提示"即将上线"），Phase B 补。
   - 桌面布局，无移动端分支。

6. **`components/analyzer/AnalysisTab.tsx`**：
   - 章节范围选择 + "开始分析"按钮 -> `startAnalysis`。
   - 进度：轮询 `getTask(taskId)`，显示当前章/总章/状态（running/paused/completed/completed_with_errors）。暂停/取消按钮。
   - 失败章重试入口。
   - **不显示** analyzer 旧的云端成本估算 UI（那套待删）--或显示一个简化的"预估 X 章 · 约 Y 分钟"。
   - 提取走主应用配的豆包 API（Phase 2 已接好），无需 analyzer 云端配置。

**Phase A 验证**：点"设定"-> 左侧栏在 -> 看到自己的小说列表 -> 点进分析页 -> 点开始分析 -> 进度推进 -> 跑完看章节分析状态。三皮肤下样式正常。

### Phase B：可视化 Tab（重型，后续）

关系图（`@antv/g6`）、地图（`leaflet`/`maplibre`）、时间线（recharts/d3）、百科。这些带重型依赖，每个 Tab 独立搬运 + 用主应用配色重写主题（不重写可视化渲染内核，只换 token）。

- `lib/api/analyzer.ts` 补：entities/graph/map/timeline/encyclopedia/factions/conflicts 端点。
- 每个 Tab 一个组件：`GraphTab.tsx`、`MapTab.tsx`、`TimelineTab.tsx`、`EncyclopediaTab.tsx`。
- 依赖加入主应用 `package.json`（G6/leaflet/d3 等），按需 lazy load（vite 手动 chunk 已有先例）。
- 逐个 Tab 做，每个独立验证。

## 要删（Phase A 不动，Phase B 后或 Phase 6 统一清）

- `App.tsx:159-162` 的 `window.location.href='/analyzer/'`（Phase A 改 setView 时即删）。
- `frontend/src/analyzer/`（旧独立 SPA 源码）--Phase A 后主应用不再依赖，Phase 6 删。
- `backend/aireader/dist/`（旧 SPA 构建产物 + 托管）--主应用不再跳 `/analyzer/` 前端后可删；`/analyzer/api/*` 后端路由保留。
- analyzer 的 `ReadingPage`/`ScreenplayPage`/`MapEnginePOC`/Demo 页/移动端布局--随旧 SPA 一起删。

## 风险

- **Phase A 进度轮询**：analyzer 用 WS 广播进度 + `GET /analysis/{task_id}` 轮询。主应用用轮询即可（简单），不引 WS。前端轮询间隔 1-2s，任务结束停。
- **样式一致性**：新页面要和 HomePage/NovelWritePage 观感统一。以 HomePage 的卡片、空状态、loading 为参照。
- **Phase B 体积**：G6/leaflet/d3 加进主应用 bundle 会增大。靠 lazy load + 手动 chunk 控制，首屏不加载。
- **`analyzer-detail` 的 Tab 状态**：切 Tab 不重新拉数据，组件 unmount 丢状态--用主应用现有模式（或轻量 zustand）管理。Phase A 只有分析 Tab，暂不涉及。

## 推荐执行

先 Phase A（书架 + 分析页），验证"侧栏在 + 样式统一 + 能跑分析"。Phase B 可视化按需逐个做。
