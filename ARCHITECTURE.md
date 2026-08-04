# LazilyNovel 架构详解

> 给"想接手代码的人"看的，不是给"看产品介绍的人"看的。
> 字段、模块、数据流、为什么这么写。

---

## 一句话

**FastAPI（22+ router / 27 service）+ React 19（70+ 组件）+ SQLAlchemy + Postgres + Neo4j + Graphiti + Tiptap + zustand + Tailwind 4。**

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
│  │ ─ CORS       │ │ ai / analysis / auth / chapters /       ││
│  │ ─ RequestID  │ │ character / graph / import_export /     ││
│  │ ─ RateLimit  │ │ llm_endpoints / manga / outlines /      ││
│  │              │ │ prediction / refs / reports / stories / ││
│  │              │ │ system / tasks / thumbnails / users /   ││
│  │              │ │ volumes（含 _sse / _prediction_helpers）││
│  └──────────────┘ └─────────────────────────────────────────┘│
│  ┌─────────────────────────────────────────────────────────┐ │
│  │ Services (19)                                           │ │
│  │ analysis / character_profile / embedding /              │ │
│  │ graphiti_compat / image_model / insight_forge /         │ │
│  │ interview / llm_endpoint / manga_jobs /                 │ │
│  │ novel_graph / outline / paths / prediction /            │ │
│  │ prompts / report_agent / simulation / story /           │ │
│  │ task_manager / text_model                               │ │
│  └─────────────────────────────────────────────────────────┘ │
│  ┌──────────┐ ┌──────────┐ ┌────────────────────────────────┐│
│  │ AppError │ │ deps.py  │ │ Lifespan: 启动校验 / Neo4j 拉起 ││
│  │ 统一异常 │ │ owner校验│ │           cleanup_stale_jobs   ││
│  └──────────┘ └──────────┘ └────────────────────────────────┘│
└──────────────────────────────────────────────────────────────┘
        │                      │                      │
        ▼                      ▼                      ▼
┌──────────────┐      ┌─────────────────┐    ┌──────────────────┐
│  Postgres    │      │   Neo4j 5.26    │    │  外部 LLM 端点     │
│  (业务数据)   │      │  (知识图谱节点)  │    │  (用户配置的)     │
│  via SQLAlchemy     │  via Graphiti   │    │  via httpx + SSE │
│  + Alembic   │      │  bolt://7687    │    │                  │
└──────────────┘      └─────────────────┘    └──────────────────┘
```

---

## 数据模型（核心 7 张表）

```
User ─┬─ Story ─┬─ Volume ── Chapter
      │         ├─ Foreshadowing（伏笔）
      │         └─ Manga（分镜 / 图像作业）
      │
      ├─ LlmEndpoint（用户的 LLM 端点配置 + Fernet 加密的 api_key）
      │
      └─ Usage（调用次数 / 配额追踪）
```

### 关键字段

- **User.id**：当前 `_SINGLE_USER_ID = 1` 硬编码（见 [SECURITY.md](SECURITY.md)）
- **Story / Chapter / Volume**：典型的卷-章二级结构，按 `order_index` 排序
- **Foreshadowing**：`status` 枚举追踪伏笔（待回收 / 已回收 / 已废弃）
- **LlmEndpoint.api_key**：永远以 Fernet 加密形式存储，`SECRET_KEY` 是 Fernet 密钥
- **Manga**：`status / progress` 通过 SSE 推给前端

迁移历史在 `backend/alembic/versions/`，按时间命名。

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

## 知识图谱（Graphiti + Neo4j）

`backend/app/services/novel_graph_service.py` 是入口。

### 启动

应用 lifespan 里调 `docker compose up -d neo4j`（如果检测不到容器在跑）。这种**应用层调度容器**的写法是为了让作者本机一键启动，**生产部署由 docker-compose 显式拉起 Neo4j**（见"部署"节）。

### 单例

`get_graphiti()` 是 async，内部用 `asyncio.Lock` + double-check 保护初始化（单例只建一次）。

### 章节灌入

每写完一章触发 `build_graph_background`：
1. Embedding：默认 Ollama 的 `bge-m3`（1024 维）
2. Graphiti `add_episode`：抽取实体 / 关系 / 时序事件
3. 自动维护人物状态、伏笔、地点等节点

### 用户感知

**永远不让用户看到"图谱"两个字**。所有图谱产出都翻译成"自动设定卡 / 角色档案 / 时间线 / 伏笔追踪"等具体功能。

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
   └─ RightAssistant              （右：AI 助手，3 Tab）
      ├─ Tab 分析:  大纲偏离度 / 伏笔追踪 / 时间线 / 情节脑图
      ├─ Tab 设定:  角色 / 背景 / 势力 / 地点 / 物品
      └─ Tab 对话:  ChatPanel（接收选区气泡的"询问"）
```

### 状态管理

- **`genStore.ts`**：zustand store，AI 任务全局态（busy / 中断 / 当前流）
- **`useStoryNavigation` / `useChapterCRUD` / `useVolumeCRUD`**：业务 hooks
- **`useSkin`**：写 `:root[data-skin]` 并持久化 localStorage

### API 封装

`frontend/src/lib/api/` 按业务分文件（stories / chapters / characters / ...）。`api.ts` 是入口，导出的 `request()` 处理 JSON / SSE / 错误统一。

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

会做：清理旧端口 → 起 Neo4j → 起后端 → 起前端 → 打开浏览器。

### 生产（已容器化）

`docker-compose.yml` 已包含 postgres / neo4j / backend / frontend（backend 与 frontend 带 `profiles: ["prod"]`），完整启动：

```bash
docker compose --profile prod up -d --build
```

后端/前端各有自己的 Dockerfile（前端多阶段：build → nginx）。

### CI

`.github/workflows/ci.yml` 跑 ruff + compileall + pytest（后端），tsc + eslint + vitest（前端），docker 构建 sanity。

---

## 已知架构问题（写在前面比埋着好）

| 问题 | 位置 | 现状 |
|---|---|---|
| `_SINGLE_USER_ID = 1` 硬编码鉴权 | `deps.py` | 单用户模式，多用户时需恢复 JWT（auth 路由只剩 /me） |
| `audio.py` / `tasks.py` 等 router 鉴权一致性 | `routers/*` | 已统一加 router 级依赖，但 `thumbnails.py` 是静态资源例外 |
| 后台任务复用请求级 session | `chapters.py` `_update_graph` | 已改为任务内新建 `SessionLocal()` |
| `api.ts` 兼容层（约 470 行） | `frontend/src/api.ts` | 双形态 API 并存，PR2 遗留，待收敛到 `lib/api/*` |
| `genStore.ts` Map 生命周期 | `frontend/src/genStore.ts` | `clear()` 由调用方在完成后触发，长期会话需留意 |
| PG 全文搜索无 GIN 索引 | `search_service.py` | 中文场景需 pg_trgm / zhparser 方案 |
| `IntegrityError` 全转 409 | `main.py` | 拆开 unique / fk / not-null 区分（低优先） |

---

## 给新人的"读代码顺序"

1. `backend/app/main.py` → 看应用怎么启动、中间件、异常 handler
2. `backend/app/core/config.py` → 看所有环境变量
3. `backend/app/routers/stories.py` → 最厚的路由，看典型的 CRUD + 业务调度
4. `backend/app/services/novel_graph_service.py` → 知识图谱怎么集成
5. `frontend/src/App.tsx` → 顶层 Tab + 路由
6. `frontend/src/components/WritePage.tsx` → 主战场
7. `frontend/src/components/SelectionAIBubble.tsx` → 选区气泡（行业里少有的 ProseMirror 时序处理）

读完这 7 个文件，整套系统的骨架就清楚了。
