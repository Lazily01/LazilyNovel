# 懒人写作 架构详解

> 给"想接手代码的人"看的，不是给"看产品介绍的人"看的。
> 字段、模块、数据流、为什么这么写。

---

## 一句话

**FastAPI（30 router / 48 service）+ 作品分析引擎（analysis_engine，同进程挂载）+ React 19（120+ 组件）+ SQLAlchemy + Postgres（pgvector 向量）+ Tiptap + zustand + Tailwind 4。**

---

## 高层架构

```
┌──────────────────────────────────────────────────────────────┐
│                         浏览器                                │
│  ┌─────────────────────────────────────────────────────────┐ │
│  │  React 19 + Vite                                        │ │
│  │  ├─ 路由：App.tsx 根据顶层 Tab 切换                      │ │
│  │  ├─ 全局 store：genStore.ts (zustand) ← AI 生成状态      │ │
│  │  ├─ API 封装：api.ts + lib/api/*.ts                     │ │
│  │  ├─ 超能编辑器：Novel + Tiptap + SelectionAIBubble       │ │
│  │  └─ 皮肤系统：useSkin.ts → :root[data-skin]              │ │
│  └─────────────────────────────────────────────────────────┘ │
└──────────────────────────────────────────────────────────────┘
                                │
                          fetch / SSE
                                │
                                ▼
┌──────────────────────────────────────────────────────────────┐
│                     FastAPI（uvicorn）                        │
│  ┌──────────────┐ ┌─────────────────────────────────────────┐│
│  │ Middleware   │ │ Routers (21)                            ││
│  │ ─ CORS       │ │ ai / ai_conversations / analysis /      ││
│  │ ─ RequestID  │ │ analysis_results / audio / auth /       ││
│  │ ─ RateLimit  │ │ chapters / general_drafts / graph /     ││
│  │              │ │ import_export / llm_endpoints / manga / ││
│  │              │ │ outlines / refs / script / stories /    ││
│  │              │ │ system / tasks / thumbnails / users /   ││
│  │              │ │ volumes（含 _sse 工具模块）              ││
│  └──────────────┘ └─────────────────────────────────────────┘│
│  ┌─────────────────────────────────────────────────────────┐ │
│  │ Services (25)                                           │ │
│  │ agent_base / audiobook / context_compressor /           │ │
│  │ conversation_summary / conversation_tools /             │ │
│  │ ebook_parser / image_model / llm_endpoint /             │ │
│  │ manga_jobs / memory_facts / memory_inject /             │ │
│  │ novel_split / outline / paths / prompts / script /      │ │
│  │ search / story / storyboard / style / task_manager /    │ │
│  │ text_model / tool_guard / tts / writing_context         │ │
│  └─────────────────────────────────────────────────────────┘ │
│  ┌─────────────────────────────────────────────────────────┐ │
│  │ 作品分析引擎 analysis_engine（同进程挂载）               │ │
│  │ src/db/*_store：analyzer_* 事实表读写                   │ │
│  │ src/services/analysis_service：逐章事实抽取任务          │ │
│  │ src/services/entity_aggregator：实体档案聚合            │ │
│  └─────────────────────────────────────────────────────────┘ │
│  ┌──────────┐ ┌──────────┐ ┌────────────────────────────────┐│
│  │ AppError │ │ deps.py  │ │ Lifespan: 启动校验 / 分析引擎   ││
│  │ 统一异常 │ │ owner校验│ │ 初始化 / cleanup_stale_jobs     ││
│  └──────────┘ └──────────┘ └────────────────────────────────┘│
└──────────────────────────────────────────────────────────────┘
        │                      │                      │
        ▼                      ▼                      ▼
┌──────────────────────────────┐      ┌──────────────────┐
│  Postgres                   │      │  外部 LLM 端点     │
│  业务数据 + analyzer_*       │      │  (用户配置的)     │
│  + pgvector 向量（语义检索） │      │  via httpx + SSE │
│  via SQLAlchemy + Alembic  │      │                  │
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

1. **文本生成**（续写 / 润色 / 内联生成）→ 前端 `genStore.ts` 接收 chunks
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

按 `SidebarKey` 切顶层 Tab：

| key | label | 页面组件 |
|---|---|---|
| `home` | 首页 | `HomePage.tsx` |
| `novel` | 小说写作 | `NovelWritePage.tsx` → `WritePage.tsx` |
| `general` | 通用写作 | `GeneralWritePage.tsx`（建设中） |
| `ai` | AI 工具 | `AIToolsPage.tsx`（建设中） |
| `manga` | 漫画工坊 | `MangaPanel.tsx` 容器 |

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

- **`genStore.ts`**：zustand store，AI 任务全局态（busy / 中断 / 当前流）
- **`useStoryNavigation` / `useChapterCRUD` / `useVolumeCRUD`**：业务 hooks
- **`useSkin`**：写 `:root[data-skin]` 并持久化 localStorage

### API 封装

`frontend/src/lib/api/` 按业务分文件（stories / chapters / graph / ...）。`api.ts` 是入口，导出的 `request()` 处理 JSON / SSE / 错误统一。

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

`.github/workflows/ci.yml` 跑 ruff + compileall + pytest（后端），tsc + eslint + vitest（前端），docker 构建 sanity。pytest 用 SQLite in-memory，不依赖任何外部服务。

---

## 已知架构问题（写在前面比埋着好）

| 问题 | 位置 | 现状 |
|---|---|---|
| `_SINGLE_USER_ID = 1` 硬编码鉴权 | `deps.py` | 单用户模式，多用户时需恢复 JWT（auth 路由只剩 /me） |
| `audio.py` / `tasks.py` 等 router 鉴权一致性 | `routers/*` | 已统一加 router 级依赖，但 `thumbnails.py` 是静态资源例外 |
| `api.ts` 兼容层（约 470 行） | `frontend/src/api.ts` | 双形态 API 并存，PR2 遗留，待收敛到 `lib/api/*` |
| `genStore.ts` Map 生命周期 | `frontend/src/genStore.ts` | `clear()` 由调用方在完成后触发，长期会话需留意 |
| PG 全文搜索无 GIN 索引 | `search_service.py` | 中文场景需 pg_trgm / zhparser 方案 |
| `IntegrityError` 全转 409 | `main.py` | 拆开 unique / fk / not-null 区分（低优先） |
| `memory_facts.search_graph` 是关键词匹配 | `memory_facts.py` | 原图谱语义检索（向量+rerank）随 Graphiti 移除，语义查询能力待补 |

---

## 给新人的"读代码顺序"

1. `backend/app/main.py` → 看应用怎么启动、中间件、异常 handler、分析引擎挂载
2. `backend/app/core/config.py` → 看所有环境变量
3. `backend/app/routers/stories.py` → 最厚的路由，看典型的 CRUD + 业务调度
4. `backend/app/services/memory_facts.py` → 作品记忆怎么从分析引擎事实层取数
5. `backend/analysis_engine/src/db/main_app_bridge.py` → 分析引擎怎么读主应用正文
6. `frontend/src/App.tsx` → 顶层 Tab + 路由
7. `frontend/src/components/WritePage.tsx` → 主战场
8. `frontend/src/components/SelectionAIBubble.tsx` → 选区气泡（行业里少有的 ProseMirror 时序处理）

读完这 8 个文件，整套系统的骨架就清楚了。
