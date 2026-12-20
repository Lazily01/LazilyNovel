# 产品评审报告

> 角色：产品评审（Product Review）｜项目：LazilyNovel｜调研方式：codegraph 静态读码（未运行、未改码）

## 一句话结论

核心闭环「扫榜 → 拆解 → 拍板 → 出规划 → 建书 → 写作」在 MarketFlow 内已真正端到端跑通且带双重恢复，工程质量值得肯定；但存在 1 个 P0（爬榜 cookie 入库）、若干半成品/信息架构过载（分析子系统 12 页平级、PrintingView 孤儿组件），以及两套"大纲"存储可能分叉的隐患。

## 关键发现（按 P0 → P2 排序）

### P0
- **爬榜登录凭据被 git 跟踪且未忽略**
  `backend/scripts/.qimao_cookies.json`（git status 显示 `M`；`.gitignore` 无匹配，已被 `git ls-files` 确认入库）。
  问题：这是七猫扫榜用的登录 cookie，属明文凭据，进版本库等于把账号会话写入历史，任何能看仓库的人均可复用。
  建议：立即加 `.gitignore` + 从跟踪中移除（`git rm --cached`）+ 轮换 cookie；凭据改走环境变量/本地私有文件。

### P1
- **PrintingView 是孤儿半成品，全仓无人引用**
  `frontend/src/components/homePage/genWizard/PrintingView.tsx`（未跟踪）连同 `printing.css`、`text.ts`。
  codegraph 仅能在本文件内定位 `PrintingView`，无任何 import 调用方——建书向导的"付印视图"写了但没接线。
  问题：死代码 + 暗示"生成中/付印"体验被搁置，产品叙事不完整。
  建议：要么在 GenWizard 流程里接上，要么本次改动一并删除，避免仓库熵增。

- **分析子系统 12 个页面平级、空间视图三件套重叠**
  `frontend/src/analysis/pages/`：OverviewPage / ChapterMapPage / ConflictsPage / EncyclopediaPage / FactionsPage / ForeshadowingPage / GraphPage / MapPage / StorylineView / StylePage / TimelinePage / AnalysisBookshelf。
  问题：`MapPage`、`ChapterMapPage`、`GraphPage` 三者都是"地图/关系图"可视化，认知上高度雷同；`EncyclopediaPage` 与 `FactionsPage`（阵营）信息可合流。12 个平级 tab 对单一作者过载，本次未提交改动里这 12 页几乎全被改，说明正在重构却没先收敛 IA。
  建议：空间视图合并为「地图」单页（子切分：地理/章节/关系图）；阵营并入百科/关系视图；先定信息架构再改样式。

- **两套"规划/大纲"写入路径可能分叉**
  MarketFlow/GenWizard 走 `POST /ai/apply-outline` → `story_bootstrap` 落 `Story.bible` + `craft_docs(dna/beats)`（`backend/app/routers/ai.py:760`）；
  WorkflowPage 走独立 `outlines`/`craft` API 读写（`frontend/src/components/craft/WorkflowPage.tsx:44`）。
  问题：同一本小说的"大纲"存在两套存储，未确认两者是否双向同步。作者从 MarketFlow 建书后点「去工作流编辑」，看到的大纲可能与建书时不一致。
  建议：明确主从（以 story_bootstrap 产出为 source of truth），WorkflowPage 读取同一份而非自建副本；或产品上界定两者用途（建书规划 vs 章节级打磨）。

### P2
- **阶段数文档自相矛盾**
  `frontend/src/components/craft/WorkflowPage.tsx:2,62` 注释写"五阶段"，实际 `STAGES` 数组有 6 项（含"进度账本"）；`frontend/src/hooks/useStoryNavigation.ts:87` 注释又写"六阶段"。
  建议：统一为"六阶段"或调整数组，保持文档与代码一致。

- **路由命名割裂：世界观 ≠ 分析**
  导航中枢把 `/world` 叫"世界观"（`useStoryNavigation.ts:39-43`），但该子系统目录叫 `analysis/`、对外 API 是 `/api/analysis`、页面叫 `AnalysisPage`。用户心智里"世界观"和"分析"是两件事。
  建议：全站统一一套术语（推荐"作品分析"），避免侧栏/路由/文档各说各话。

- **设计稿未清理，redesign 未收敛**
  `docs/design/workbench-v3.html` 与 `workbench-v4.html` 并存，另增 `market-generating-view-v1.html`（均未跟踪）。
  问题：说明工作台 redesign 在多版间摇摆，没有定稿归档，决策难追溯。
  建议：定稿后删旧版或移入 `docs/design/archive/`。

## 值得肯定

- **核心闭环真正跑通且健壮**：`MarketFlow.tsx:162-1489` 实现 扫榜(rank)→拆解(benchmark)→候选拍板(candidates)→页内生成规划→`applyOutline` 建书→自动进写作页并开 AI 写第 1 章；且有 `localStorage` + 云端 `StoryDraft` 双恢复（`waitMarketTask` 轮询、`markStoryDraft` 标记 created）。
- **建书管线统一**：MarketFlow 与首页 GenWizard 都收敛到 `story_bootstrap`（`ai.py:775`），避免重复造轮子。
- **导航中枢质量高**：`useStoryNavigation.ts` 处理 URL 即状态、分享链接兼容、StrictMode 竞态/章节弹回都有注释与守卫，是少见的工程自觉。

## 存疑 / 需人工确认

- **WorkflowPage 可达性**：索引中 `enterWorkflow` 无调用方，但 `WritePage.tsx:72` 的 `onOpenWorkflow`（大纲弹窗「去工作流编辑」）应是其来源。需人工确认：① 从写作页大纲弹窗能否真的进入工作流；② 进入后大纲与建书时大纲是否一致（见 P1 两套存储）。
- **31 个 modified 是否"一个故事"**：大体是两个故事——① 分析子系统"世界结构可视化编辑器"重构（后端 `analysis_engine` 4 文件 + 前端 `analysis/` 12 页 + `DetailPanel`/`constants`/`visualizationFocusStore`）；② 零散 UI 打磨（`LabPage`、`WriteHubPage`、`Feed`、`MessageBubble`、`useStoryNavigation`、`index.css`）+ 爬榜脚本/`fetch_via_browser.mjs` + 测试。脚本与业务改动混在同一批，提交前建议拆分。
- **提交前硬约束**：本次包含 `.qimao_cookies.json`（P0 凭据），务必先处理再提交，否则泄露入历史。
