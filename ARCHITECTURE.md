# 懒人写作 架构详解

> 给"想接手代码的人"看的，不是给"看产品介绍的人"看的。
> 字段、模块、数据流、为什么这么写。

---

## 一句话

**FastAPI（29 个路由文件 / 43 个服务模块）+ 作品分析引擎（analysis_engine，同进程挂载）+ React 19（125 个 tsx）+ SQLAlchemy + Postgres（pgvector 向量）+ Tiptap + zustand + Tailwind 4。**

> 规模口径（2026-09-03 实测）：后端主应用 2.63 万行、分析引擎 4.16 万行、前端 4.88 万行。
> 路由数按 `app/routers/` 下非 `__init__`/`_sse` 的 `.py` 计（注册到应用的 router 对象是 35 个，
> 部分文件导出多个）；服务数按 `app/services/` 下的模块计（含 `blueprint_service/`、`conversation_tools/` 两个包）。

---

## 高层架构

```
┌──────────────────────────────────────────────────────────────┐
│                         浏览器                               │
│  ┌─────────────────────────────────────────────────────────┐ │
│  │  React 19 + Vite                                        │ │
│  │  ├─ 路由：react-router-dom@7（useStoryNavigation 驱动） │ │
│  │  ├─ 主状态：业务 hooks（无全局 store）                  │ │
│  │  ├─ API 封装：lib/api/*.ts（client.ts 统一 request/SSE）│ │
│  │  ├─ 超能编辑器：Novel + Tiptap + SelectionAIBubble      │ │
│  │  ├─ 世界观模块：analysis/（共壳与统一皮肤 + WorldActions） │ │
│  │  └─ 皮肤系统：useSkin.ts → :root[data-skin]             │ │
└──────────────────────────────────────────────────────────────┘
                                │
                          fetch / SSE
                                │
                                ▼
┌──────────────────────────────────────────────────────────────┐
│                     FastAPI（uvicorn）                       │
│  ┌──────────────┐ ┌─────────────────────────────────────────┐│
│  │ Middleware   │ │ Routers (29)                            ││
│  │ ─ CORS       │ │ ai / ai_conversations / analysis /      ││
│  │ ─ RequestID  │ │ analysis_results / audio / auth /       ││
│  │ ─ RateLimit  │ │ chapters / craft / general_drafts /     ││
│  │              │ │ graph / import_export /                 ││
│  │              │ │ llm_endpoints / market / manga /        ││
│  │              │ │ memory_corrections / outlines /         ││
│  │              │ │ prompt_templates / refs / script /      ││
│  │              │ │ script_writing / story_drafts /         ││
│  │              │ │ stories / style / system /              ││
│  │              │ │ task_models / tasks / thumbnails /      ││
│  │              │ │ users / volumes                         ││
│  └──────────────┘ └─────────────────────────────────────────┘│
│  ┌─────────────────────────────────────────────────────────┐ │
│  │ Services (43) — 按业务域                                │ │
│  │ AI/LLM：text_model / agent_base / prompts /             │ │
│  │     conversation_tools / tool_guard                     │ │
│  │ 作品记忆：memory_facts / memory_inject /                │ │
│  │     recall_service / writing_context                    │ │
│  │ 写作生成：chapter_writer / blueprint_service            │ │
│  │     / outline_service / craft_material                  │ │
│  │ 导入：ebook_parser / novel_split_service                │ │
│  │ 多媒体：manga_jobs / image_model / tts_service          │ │
│  │ 其他：task_manager / market_service /                   │ │
│  │     style_service / search_service                      │ │
│  └─────────────────────────────────────────────────────────┘ │
│  ┌─────────────────────────────────────────────────────────┐ │
│  │ 作品分析引擎 analysis_engine（同进程挂载）              │ │
│  │ src/db/*_store：analyzer_* 事实表读写                   │ │
│  │ src/services/analysis_service：逐章事实抽取任务         │ │
│  │ src/services/entity_aggregator：实体档案聚合            │ │
│  └─────────────────────────────────────────────────────────┘ │
│  ┌──────────┐ ┌──────────┐ ┌────────────────────────────────┐│
│  │ AppError │ │ deps.py  │ │ Lifespan: 启动校验 / 分析引擎  ││
│  │ 统一异常 │ │ owner校验│ │ 初始化 / cleanup_stale_jobs    ││
│  └──────────┘ └──────────┘ └────────────────────────────────┘│
└──────────────────────────────────────────────────────────────┘
        │                      │                      │
        ▼                      ▼                      ▼
┌──────────────────────────────┐      ┌──────────────────┐
│  Postgres                    │      │  外部 LLM 端点   │
│  业务数据 + analyzer_*       │      │  (用户配置的)    │
│  + pgvector 向量（语义检索） │      │  via httpx + SSE │
│  via SQLAlchemy + Alembic    │      │                  │
└──────────────────────────────┘      └──────────────────┘
```

---

## 数据模型

### 主应用核心表

```
User ─┬─ Story ─┬─ Volume ── Chapter
      │         ├─ Foreshadowing（伏笔，写作侧手动追踪）
      │         └─ Manga（分镜 / 图像作业）
      │
      ├─ LlmEndpoint（用户的 LLM 端点配置 + Fernet 加密的 api_key）
      │
      └─ Usage（调用次数 / 配额追踪）
```

### 分析引擎事实表（analyzer_* 前缀，同一 Postgres）

作品记忆的数据层。Alembic 迁移 `a9e8f7c6b5d4`（事实表）+ `a7f3e9d2c1b5`（pgvector 向量表）
引入，正文不重复存储——唯一来源是主应用 `chapters` 表
（`analysis_engine/src/db/main_app_bridge.py` 桥接读取并剥 HTML）。

**数据访问已统一**：21 张 analyzer_* 表全部 ORM 建模（`app/models/analyzer.py`，
与主应用共享 `Base.metadata`），迁移冒烟测试把它们与主应用表一样纳入
「迁移与模型零漂移」保障；引擎侧统一走 `async_session`（src/db/database.py），
裸 SQL / 裸连接层（get_connection/jsonb_bind）已删除。主应用不直接读写
analyzer_* 表，跨域访问统一走 `src/db.*_store` / bridge：

- `analyzer_chapters`：章节分析状态（pending / completed / failed、is_excluded）
- `analyzer_chapter_facts`：每章 `ChapterFact` JSON（事实抽取产出）
- `analyzer_analysis_tasks`：抽取任务（running / paused / cancelled 等）
- `analyzer_entity_overrides`：用户手动修正覆盖层（别名归并/拆分、伏笔状态）
- `analyzer_world_structure[_overrides]`、`analyzer_entity_dictionary` 等世界设定结构
- `analyzer_chapter_embeddings` / `analyzer_entity_embeddings`：pgvector 1024 维向量

### 关键字段

- **User.id**：当前 `SINGLE_USER_ID = 1` 硬编码（见 [SECURITY.md](SECURITY.md)）
- **Story / Chapter / Volume**：典型的卷-章二级结构，按 `order_index` 排序
- **Foreshadowing**：`status` 枚举追踪伏笔（待回收 / 已回收 / 已废弃）
- **LlmEndpoint.api_key**：永远以 Fernet 加密形式存储，`SECRET_KEY` 是 Fernet 密钥
- **Manga**：`status / progress` 通过 SSE 推给前端

迁移历史在 `backend/alembic/versions/`，按时间命名。

---

## 作品记忆（分析引擎事实层）

写作侧"记忆"能力（同步按钮、伏笔追踪、角色发现、对话记忆注入）的数据源。
2026-08 之前这里挂的是 Graphiti 知识图谱（Neo4j 容器 + graphiti-core），
已整体移除，改由 analysis_engine 的事实层统一承担。

### 数据流

```
写作侧                                    analysis_engine
────────                                  ──────────────
POST /api/stories/{id}/build-graph   →    AnalysisService.start()
                                          ├─ 逐章读主应用 chapters 表
                                          ├─ LLM 抽取 ChapterFact
                                          │  （人物/关系/地点/物品/组织/
                                          │   事件/概念/伏笔/空间关系/世界声明）
                                          ├─ 写 analyzer_chapter_facts
                                          └─ 任务状态 analyzer_analysis_tasks
GET /api/stories/{id}/graph-status   ←    chapter_store + 实体/伏笔聚合统计
GET /api/stories/{id}/foreshadowing  ←    foreshadowing_service（按名聚合、状态随章节演进）
PUT /api/stories/{id}/foreshadowing/
    {uuid}/status                    →    entity_override_store 写覆盖层
GET /api/stories/{id}/graph-characters ← entity_aggregator 人物实体
```

适配层是 `backend/app/services/memory_facts.py`：import analysis_engine 的
`src.*` 模块，把聚合结果翻译成写作侧消费的形状，并封装任务启动/取消。
`backend/app/routers/graph.py` 只做薄路由（保留 build-graph / graph-status /
foreshadowing 等端点，语义从"图谱构建"变为"作品记忆同步"）。

### 抽取任务

- 由 `AnalysisService` 异步执行，支持 pause / cancel / resume（WebSocket 广播进度）
- 章节范围：全量（跳过已完成章）、单章（force 重抽）、按卷
- LLM 走分析引擎自己的客户端（`src/infra/llm_client.py`）与 `prompt_registry`（按名加载提示词文件）

### 记忆消费点

- **AI 对话工具**（`conversation_tools.py`）：LLM 按需调 `memory_facts` 查角色/伏笔/事件
- **记忆注入**（`memory_inject.py`）：从消息关键词匹配 ChapterFact 注入 system prompt
- **写作侧辅助端点**（`analysis.py`）：开写状态卡 / 角色快照 / 在场角色
- **前端**：GraphStatusBar（同步入口+进度）、MemoryDashboard（伏笔/角色预警）、
  ForeshadowingPanel（状态手动修正）、useCharacterCRUD（从记忆发现角色）

### 用户感知

**永远不让用户看到"图谱"两个字**。所有产出都翻译成"作品记忆 / 自动设定卡 /
角色档案 / 伏笔追踪"等具体功能。

---

## 鉴权（当前状态）

```python
# backend/app/deps.py
_SINGLE_USER_ID = 1

def get_current_user(db: Session = Depends(get_db)) -> User:
    user = db.get(User, _SINGLE_USER_ID)
    if not user:
        raise UnauthorizedError(...)
    return user
```

**意思**：任何能打到 `:8000` 的请求都被当作 `id=1` 的 admin。`auth` 路由只剩一个 `/me`。

**配套但未启用的能力**（`requirements.txt` 已装）：
- `python-jose` / `passlib` / `bcrypt` —— 留作 JWT 路径
- `Fernet` —— 已用于加密 LLM API Key

未来要恢复多用户鉴权时：
1. 重新启用 `auth` 路由的 `/login` `/register`
2. 把 `get_current_user` 改成读 JWT
3. 所有 `Depends(get_current_user)` 不用改（接口稳定）
4. `get_owned_story` / `get_owned_chapter` 已经按 `user_id` 过滤，恢复多用户时是天然安全的

---

## 异常体系

```
AppError                          ← 业务异常基类
├─ NotFoundError      → 404
├─ ValidationError    → 422
├─ UnauthorizedError  → 401
├─ ForbiddenError     → 403
├─ ConflictError      → 409
├─ RateLimitError     → 429
└─ ExternalServiceError → 502
```

`main.py` 的全局 handler 把：
- `AppError` → 用其 `status_code` + 结构化 JSON
- `IntegrityError` → 409
- `OperationalError` → 503
- 其他 `Exception` → 500（dev 下泄露异常类型，prod 下静默）

每条响应都带 `x-request-id` header，业务日志都打了 `request_id_ctx`，可串联排查。

---

## 限流

`backend/app/core/ratelimit.py` 实现了**进程内存的滑动窗口**。

- 默认关（`RATE_LIMIT_ENABLED=false`）
- 开启后按客户端 IP（`x-forwarded-for[0]`，未做 trusted proxy 白名单）限流
- 不同路由可挂不同上限：`@router.get("/...", dependencies=[ratelimit("60/minute")])`
- **多 worker 部署不能用**，必须切 Redis（`REDIS_URL`）

---

## AI 流式（SSE）

`backend/app/routers/_sse.py` 提供统一的 SSE 工具。两类长任务用它：

1. **文本生成**（续写 / 润色 / 内联生成）→ 前端 `lib/api/streams.ts` 的 `streamAIAssist` / `streamAIChat` / `streamInlineComplete` 接收 chunks
2. **漫画作业**（分镜 → 多图）→ 前端 `MangaProgressBar` 显示进度

事件格式：

```
event: chunk
data: {"text": "...", "done": false}

event: error
data: {"message": "..."}

event: done
data: {"id": ..., ...}
```

前端 `lib/sse.ts` 的解析器处理这三种事件边界。

---

## 前端架构

### 顶层（App.tsx）

**是真正的 URL 路由（`react-router-dom@7`），不是 Tab state。** 路由逻辑集中在
`frontend/src/hooks/useStoryNavigation.ts`（用 `useLocation` / `useNavigate` 实现），
侧边栏只负责调 `navigate()`。章节号以 `?chapter=N` 写在 URL 上，可分享、刷新可恢复。

| 路径 | 说明 | 页面组件 |
|---|---|---|
| `/` | 工作台 | `homePage/` + `home/v2/` |
| `/write` | 写作中枢 | `WriteHubPage.tsx` |
| `/story/:id?chapter=N` | 写作页 | `WritePage.tsx` |
| `/market` | 扫榜 / 一句话建书 | `market/MarketFlow.tsx` |
| `/world`、`/overview/:id` 等 | 世界观工作台 | `analysis/` 子系统（共壳统一 `BrowserRouter`，含书架与 10 个作品维度页） |
| `/lab` | 实验室 | `LabPage.tsx` |

> `/world` 与各世界观作品子页（`/overview/:id`、`/persons/:id`、`/foreshadowing/:id`、`/chapmap/:id`、`/encyclopedia/:id`、`/hub/:id`、`/factions/:id`、`/scenes/:id`、`/style/:id`、`/analysis/:id`）已并入主应用同一个 `BrowserRouter` 壳层，统一由 `useStoryNavigation.ts` 调度，并通过 `WorldActionsContext` 与写作页互通（「回到稿纸」/ 章节跳转 / 模型设置）。

### 小说写作页结构

```
NovelWritePage
└─ WritePage
   ├─ TopBar / ChapterTitleBar
   ├─ VolumeChapterTree           （左：章节列表）
   ├─ Editor（Tiptap）             （中：正文编辑器，挂载 prose-write）
   │  ├─ SelectionAIBubble        （选中文字浮气泡：扩写 / 缩写 / 润色 / 重写 / 询问）
   │  └─ AIInlineCard             （AI 流式生成的内联卡片）
   └─ RightAssistant              （右：AI 助手）
      ├─ 分析:  大纲偏离度 / 伏笔追踪 / 时间线 / 情节脑图
      ├─ 设定:  角色 / 背景 / 势力 / 地点 / 物品
      └─ 对话:  ChatPanel（接收选区气泡的"询问"）
```

### 状态管理

**主程序没有全局 store。** 早期文档提到的 `genStore.ts` 已随重构移除，AI 生成态改由 hook 局部持有：

- **`useAIStream`**：AI 流式状态机（`idle → streaming → done / error`），内部包 `streamAIAssist`
- **`useStoryNavigation`**：主状态中枢（story / chapters / volumes / currentIdx / loading）
- **`useChapterCRUD` / `useVolumeCRUD` / `useConfirmDialog`**：业务 hooks
- **`useSkin`**：写 `:root[data-skin]` 并持久化 localStorage
- **全局 zustand 只存在于 `analysis/` 子系统**：`analysis/stores/` 下 9 个 store（带 `persist`）

### API 封装

`frontend/src/lib/api/` 按业务分文件（stories / chapters / graph / ...），统一入口是
`client.ts` 导出的 `request()`：处理 JSON、`ApiError`（后端 `{error:{code,message,detail}}`）、
60s 超时与 `subscribeApiError` 全局错误分发。SSE 由同文件的 `streamSse()` 异步生成器手写解析
（支持 `\n\n` / `\r\n\r\n` / `\r\r` 三种边界），`streams.ts` 再包成回调式 API 并返回 `AbortController`。

> 历史遗留的 `frontend/src/api.ts` 兼容层（约 470 行）已删除，全部收敛到 `lib/api/*`。

---

## 皮肤系统

```
:root[data-skin='light']  → 默认变量值
:root[data-skin='sepia']  → 羊皮纸（暖色）
:root[data-skin='dark']   → 夜读黑
```

通过 CSS 变量映射 + 部分硬编码 Tailwind 类的 `!important` 覆盖（已知技术债：未来 Tailwind 4 `@theme` 改造时会收口）。

新加的 `manuscript-card` / `bookmark-button` 已经走变量驱动，不依赖 `!important`。

---

## 部署

### 本机（macOS / Linux）

```bash
./start.command
```

会做：清理旧端口 → 起后端（含 `alembic upgrade head`）→ 起前端 → 打开浏览器。
基础设施只有 Postgres（`docker compose up -d`），无其他外部容器。

### 生产（已容器化）

`docker-compose.yml` 包含 postgres / backend / frontend（backend 与 frontend 带 `profiles: ["prod"]`），完整启动：

```bash
docker compose --profile prod up -d --build
```

后端/前端各有自己的 Dockerfile（前端多阶段：build → nginx）。

### CI

`.github/workflows/ci.yml` 跑 ruff + compileall + startup_selfcheck + `pip-audit --strict` + SQLite pytest（`backend`）、真实 pgvector Postgres 集成回归（`backend-pg`，`pytest -m integration`），`check:security` + `check:dead` + eslint + vitest + build（`frontend`），以及容器构建与运行态冒烟（`docker`）。

---

## 已知架构问题（写在前面比埋着好）

| 问题 | 位置 | 现状 |
|---|---|---|
| `_SINGLE_USER_ID = 1` 硬编码鉴权 | `deps.py` | 单用户模式，多用户时需恢复 JWT（auth 路由只剩 /me） |
| `audio.py` / `tasks.py` 等 router 鉴权一致性 | `routers/*` | 已统一加 router 级依赖，但 `thumbnails.py` 是静态资源例外 |
| **分析引擎 ↔ 主应用双向依赖** | `analysis_engine/src/**`（34 文件 / 56 处 `from app.*`，其中 31 处是函数内延迟 import） | 引擎无法独立 import / 独立测试。延迟 import 是撞 `ImportError` 后的打补丁痕迹，非设计。见 [ADR-0001](docs/adr/ADR-0001-decouple-analysis-engine.md) |
| **分析引擎测试集中在数据层** | `backend/tests/` | 仅 `src.db/*_store`、`extraction` 纯函数、`entity_aggregator`、`alias_resolver` 有覆盖；`map_layout_service` / `geo_*` / `world_structure_agent` / `hierarchy_consolidator`（合计 16k 行）零覆盖。`data/review/` 的红楼 + 西游 golden set 未接进任何测试 |
| 前端两套平行基建 | `lib/api/client.ts`（252 行）与 `analysis/api/client.ts`（960 行） | HTTP/SSE 基建已收敛到 lib（analysis 侧 apiFetch 为 request 薄封装、3 处手写流式改 streamSse）；函数层仍未合并 |
| PG 全文搜索无 GIN 索引 | `search_service.py` | 中文场景需 pg_trgm / zhparser 方案 |
| `IntegrityError` 全转 409 | `main.py` | 拆开 unique / fk / not-null 区分（低优先） |
| `memory_facts.search_graph` 是关键词匹配 | `memory_facts.py` | 原图谱语义检索（向量+rerank）随 Graphiti 移除，语义查询能力待补 |

已解决（留档，避免重复踩坑）：`frontend/src/api.ts` 兼容层（470 行）与 `genStore.ts`
均已随重构移除，全部收敛到 `lib/api/*` 与业务 hooks；`routers/stories.py`（1068 行）
已按业务域拆为 `routers/stories/` 包（crud / blueprint / import_novel / style /
characters，2026-09-03，路由契约与注册顺序不变）。

---

## 给新人的"读代码顺序"

1. `backend/app/main.py` → 看应用怎么启动、中间件、异常 handler、分析引擎挂载
2. `backend/app/core/config.py` → 看所有环境变量
3. `backend/app/routers/stories.py` → 最厚的路由，看典型的 CRUD + 业务调度
4. `backend/app/services/memory_facts.py` → 作品记忆怎么从分析引擎事实层取数
5. `backend/analysis_engine/src/db/main_app_bridge.py` → 分析引擎怎么读主应用正文
6. `frontend/src/hooks/useStoryNavigation.ts` → **真正的路由在这**（不是 App.tsx）
7. `frontend/src/components/WritePage.tsx` → 主战场
8. `frontend/src/components/SelectionAIBubble.tsx` → 选区气泡（行业里少有的 ProseMirror 时序处理）

读完这 8 个文件，整套系统的骨架就清楚了。
