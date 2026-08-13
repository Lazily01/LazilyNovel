# 方案：analyzer 提取取代设定 Graphiti 管线

> 目标：analyzer 的提取（角色/性格/关系/地图/空间/世界结构）成为主应用**唯一的记忆来源**，和原生 Tiptap 编辑器联动；删掉设定的 Graphiti/Neo4j 管线与 analyzer 的"阅读"壳。
>
> 用户已定：章节正文走 **适配器 B**（analyzer 直接读主应用 Postgres，一份正文）。

---

## 现状（已核实）

- aireader 后端作为 FastAPI **子应用挂在 `/analyzer`**（`backend/app/main.py:234` `app.mount`），共享 8000 端口；有**独立 sqlite + chromadb**。
- analyzer 前端源码已在 `frontend/src/analyzer/`（3.7 万行 TS/TSX），可视化页（Graph/Map/Timeline/Encyclopedia）**不依赖** reading/demo 壳。
- 原项目 = 开源 AI-Reader-V2（`github.com/mouseart2025/AI-Reader-V2`），桌面 `长篇小说测试/` 有完整克隆可参照。
- 主应用 `graph.py` 已暴露实体 API：`/graph-characters`、`/entities`、`/graph-relationships`、`/entity/{name}`、`/graph-search`、`build-graph`（全/章/卷）。**前端编辑器+对话通过这组端点取记忆。**
- `memory_inject.py` 只在测试里调（`build_memory_injection`），生产未接线 → 属待删死代码。
- schema 差异：主应用 `Story.id:int`、`Chapter.novel_content`（Tiptap HTML）；analyzer `novel_id:str`、`chapters.content`（纯文本）。

## 要删（已量化）

| 类别 | 文件 | 规模 |
|---|---|---|
| 设定 Graphiti 管线 | `novel_graph_service`/`graph_ingest`/`graph_merge`/`graph_ontology`/`graph_query`/`graph_search`/`graphiti_client`/`graphiti_compat`/`dynamic_ontology`/`memory_inject`/`character_profile` | 11 文件 ~4928 行 |
| 旧设定前端 | `SettingsPage.tsx` + `components/settings/` | 半死代码 |
| Neo4j/Graphiti 依赖 | `requirements.txt`、`docker-compose.yml`、`config`、`start.command` | — |
| analyzer 阅读面（前端） | `ReadingPage`、`Demo*`(7)、`BookshelfPage`(2)、`WelcomeBanner`、`DemoLayout`/`DemoContext`/`DemoDataProvider` | — |
| analyzer 阅读面（后端） | `sample_data_service`（自动导入西游/红楼/三国）、`synopsis_generator`（推荐语） | — |
| 保留 | `series_bible_*`（设定集导出，作者有用）、`backup`/`export_import`（若非纯阅读向，验证后定） | — |

## 架构决定

1. **存储**：analyzer 保留 sqlite+chromadb 存**提取结果**（chapter_facts/entities/world_structure）；**章节正文走适配器 B** 读主应用 Postgres。结果是一份正文、一份提取结果。
2. **ID 对齐**：analyzer `novel_id = str(Story.id)`；`chapter_num = Chapter.chapter_number`。
3. **适配器边界**：保留主应用 `graph.py` 的端点契约（前端不动），把实现改成调 analyzer 的 API（`/analyzer/novels/{id}/entities` 等）。Neo4j 退场。
4. **可视化页**：把 analyzer 的 Graph/Map/Timeline/Encyclopedia/Factions/Conflicts 挪进主应用路由（如 `/story/:id/map`），丢掉 reading/demo/bookshelf 壳。
5. `build-graph` 改为调 analyzer `/analyze`，复用其任务状态机 + WS 进度。

---

## 分阶段执行（每阶段独立可验证）

### Phase 1 — 章节正文适配器（B）
**做**：改写 analyzer `chapter_store.list_chapters`/`get_chapter_content`，从主应用 Postgres `chapters`（join `volumes`）读，Tiptap HTML 现剥为纯文本。analyzer 的 `novels` 表改为薄壳或 `novel_store.get_novel` 读主应用 `Story` 表（带 genre/era/perspective 等元数据，喂给 analyzer 的题材分支）。
**删**：analyzer 自带的 EPUB 上传/章节切分导入路径（`novel_service.parse_upload`、`chapter_splitter`）不再做主入口（保留为工具函数可选）。
**验证**：通过 analyzer 接口对一个主应用 `story_id` 列出/读取章节，内容与 Postgres 一致、已去 HTML。

### Phase 2 — 提取切换
**做**：主应用 `POST /api/stories/{id}/build-graph`（+ 章/卷变体）改为调 analyzer `POST /analyzer/novels/{id}/analyze`，映射 `story_id→str`。复用 analyzer 任务状态机、`/analyze/estimate`、WS 进度广播。
**删**：`graph_ingest`/`graph_merge`/`graphiti_client`/`graphiti_compat`/`dynamic_ontology`/`novel_graph_service` 的提取逻辑不再被调用（Phase 6 物理删除）。
**验证**：主应用里点"记忆/分析"某故事 → analyzer 提取跑通 → `chapter_facts`/`entities`/`world_structure` 落 analyzer sqlite。**用一个真实 WIP 故事早测**（analyzer 提取是对经典文学调的，WIP 草稿可能行为不同）。

### Phase 3 — 实体 API 适配器（核心改接）
**做**：把主应用 `graph.py` 的 `GET /graph-characters`、`/entities`、`/graph-relationships`、`/entity/{name}`、`POST /graph-search` 实现改为转发 analyzer 对应端点（按 `story_id` 映射）。`graph.py` 变成薄转发层。
**删**：`graph_query.py`/`graph_search.py` 的 Neo4j 实现（Phase 6 物理删）。
**验证**：前端角色卡、关系图、对话注入返回 analyzer 数据；`SelectionAIBubble` 经 `useAICard` 拿到的 `context` 含 analyzer 实体；`writing_context.pick_current_characters` 的 `all_characters` 来自 analyzer。

### Phase 4 — 可视化并入主应用
**做**：把 analyzer 的 Graph/Map/Timeline/Encyclopedia/Factions/Conflicts 页挪进主应用 React 路由，挂在故事上下文下（`/story/:id/{map|graph|timeline|encyclopedia|...}`）。API base 指向主应用适配后的端点或 `/analyzer`。`NovelLayout` 改造为主应用的一个布局壳。
**删**：analyzer 的 `ReadingPage`、`Demo*`(7)、`BookshelfPage`(2)、`WelcomeBanner`、`DemoLayout`/`DemoContext`/`DemoDataProvider`、`DemoEntityCardDrawer`。
**验证**：主应用故事视图里进地图/关系图/时间线/百科，看到该故事的数据。

### Phase 5 — 编辑器联动全通
**做**：确认 `useAICard.ts`（选区气泡 context 来源）与 `AssistantChatPanel`/`ChatPanel` 取实体记忆走的是 Phase 3 适配后的端点。若要让对话按关键词注入记忆，把 `build_memory_injection` 重接为查 analyzer（否则删）。
**删**：`memory_inject.py`（若不重接）。
**验证**：Tiptap 选区扩写/润色用到该故事 analyzer 实体；对话回答感知角色/伏笔/设定。

### Phase 6 — 删除旧物 + 清理
**做**（不可逆，最后做）：物理删设定 11 个 Graphiti 文件、`SettingsPage.tsx`+`settings/`、`character_profile`（若被 analyzer 的 PersonProfile 取代）、`memory_inject`。从 `requirements.txt` 去 `graphiti-core`，从 `docker-compose.yml`/`config`/`start.command` 去 Neo4j。删 analyzer `sample_data_service`+`auto_import_samples` 调用、`synopsis_generator`、阅读/demo 前端页。清 `Sidebar` 残留"设定"项。
**验证**：后端 `pytest` + 前端 `tsc`/`vitest` 全过；`start.command` 起服务不依赖 Neo4j；无悬空 import。

---

## 风险与对策

- **不可逆删除**：Phase 6 放最后，且 git 可回退；Phase 2~5 期间保留 Neo4j 数据可读，直到所有故事用 analyzer 重分析过再退场。
- **提取质量回退**：analyzer 提取是对经典文学调的（金标准=西游/红楼），WIP 草稿/未完结可能抽取异常。Phase 2 必须拿真实 WIP 故事早测，发现问题先调 analyzer 的 prompt/validator，不回头补 Graphiti。
- **ID 映射一致性**：`story_id:int → str` 必须全链路一致，一处错位全链路查不到。建议在适配层集中一个 `to_analyzer_novel_id(story_id)` 函数。
- **存储已统一**：analyzer 的结构化数据已迁移到主应用 Postgres（`analyzer_*` 表，Alembic 管理，见迁移 a9e8f7c6b5d4 与 scripts/migrate_analyzer_sqlite_to_pg.py），仅 Chroma 向量库保留为本地文件。
- **路由前缀**：analyzer 挂在 `/analyzer`，主应用适配层转发时注意 base URL 与 CORS（已配）。

## 不在本方案范围（后续可选）

- analyzer 的 Chroma 向量库迁移（本地文件，与正文/提取结果分离，暂无必要）。
- analyzer 的 chat_ws 是否保留（如保留作主应用对话后端，另议）。
- `series_bible` 导出能力对作者的进一步打磨。

## 推荐执行顺序

Phase 1 → 2 → 3 → 5 → 4 → 6。
（先把"提取+实体供给"打通让编辑器能用到 analyzer 数据，验证核心价值；可视化并入主应用（4）可稍晚；删除（6）最后。）
