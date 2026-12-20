# 架构修复交接文档

> 生成时间：2026-09-02。供接手的 AI / 开发者继续完成架构修复。
> 起因：5 份并行架构评审（后端分层 / 分析引擎集成 / 数据层 / 前端 / 工程化）发现的问题，用户要求"除 cookie 泄露外全部修复"。
> 安全快照：`/tmp/lazilynovel-pre-refactor-20260902-150852.tar.gz`（修复前完整备份）。
> 工作区当前有大量未提交改动（见 `git status`），全部属于本修复工程，未做过任何 commit。

---

## 一、已完成（已逐一验证）

| # | 项 | 证据 |
|---|---|---|
| 1 | docker-compose 加固：5432/8000 绑 127.0.0.1、healthcheck 用 /readyz、backend_logs 死卷删除 | `docker-compose.yml` |
| 2 | requirements 拆分：运行时与 dev 分离（`requirements-dev.txt` 已建）、4 个死依赖（python-jose/bleach/slowapi/redis）已删、浮动依赖有注释 | `backend/requirements.txt` |
| 3 | 数据库备份脚本（pg_dump -Fc + 保留 N 份） | `backend/scripts/backup_db.py` |
| 4 | 章节重排单事务化：`SET CONSTRAINTS uq_*_story_number DEFERRED` + 一次 commit（迁移 `c9f4e2a7b1d8`） | `backend/app/services/story_service.py:157-223` |
| 5 | `chapters.word_count` 冗余列 + 迁移 + 回填；聚合函数 `get_word_count_aggregate` 已实现 | `backend/app/models/chapter.py:52`、`story_service.py:86-106` |
| 6 | FK 补索引迁移（usage_logs.chapter_id、stories.style_template_id） | `backend/alembic/versions/e6c1a9d4f2b7_add_fk_indexes.py` |
| 7 | 前端：`src/api.ts`（460 行兼容层）已物理删除、6 个空目录已删、3 个死组件已删 | `frontend/src/` |
| 8 | `frontend/src/lib/persist.ts` 已建（localStorage key 集中） | （45 个调用点迁移进度未验证） |
| 9 | playwright 从 package.json 移除 | `frontend/package.json` |
| 10 | .env.example 默认 DATABASE_URL 改 Postgres，SQLite 标注不兼容 | `.env.example:18-19` |
| 11 | .dockerignore / backend Dockerfile / ci.yml 已有修改（内容未逐项复核） | git status |
| 12 | ai.py 的 SSE gen 内直接 `SessionLocal()` 已清零 | grep 计数 0 |

---

## 二、待办清单（按优先级，含证据与修法）

### P0 — 实弹（会在真实场景出错）

**1. 章节列表 N+1**
- `backend/app/routers/chapters.py` 的 `list_chapters`（约 101-110 行）返回 ORM 对象、无 selectinload，而 `schemas/chapter.py` 的 `ChapterOut` 含 `messages`/`images` 关系 → 序列化每章 2 次懒加载（2N+1 条查询）。
- 修法：query 加 `.options(selectinload(Chapter.messages), selectinload(Chapter.images))`。

**2. 书架查询拉全文（word_count 地基已就绪，stories.py 未接）**
- `backend/app/routers/stories.py:177` 仍 `selectinload(Story.chapters)`——把每本书全部章节含 `novel_content` 全文拉进内存剥 HTML 算字数。
- 修法：改用 `story_service.get_word_count_aggregate(db, story_ids)`（`story_service.py:86`，注释里已写明"书架快路径"）。先读该端点完整代码，若还用章节对象取最新章节时间等信息，改用 `func.max(Chapter.updated_at)` 聚合查询替代，不要猜。

**3. `asyncio.run` 跨事件循环复用共享 async engine**
- `backend/app/routers/stories.py:609`：同步路由 `delete_story` 里 `_asyncio.run(_clean_analyzer())`。analyzer 的模块级 `create_async_engine`（`analysis_engine/src/db/database.py:29-32`）连接绑定主循环，`asyncio.run` 新 loop checkout 可能拿到 "attached to a different loop" 的连接 → 偶发 500。
- 修法（最简可靠）：删掉 asyncio.run 路径，用同步 psycopg2/SQLAlchemy `create_engine(DATABASE_URL)` 直接 `DELETE FROM analyzer_* WHERE novel_id=...` 后 dispose；或改用主应用已有的 `app/core/background.spawn` 后台任务。

**4. 全局错误信封不一致**
- `backend/app/main.py:146-187` 只注册了 AppError/IntegrityError/OperationalError/Exception 四个 handler。缺 `RequestValidationError`（422 走 FastAPI 默认 `{"detail":[...]}`）和 Starlette `HTTPException`（404/405 走 `{"detail":"Not Found"}`）——与业务信封 `{"error":{code,message,detail}}` 两种格式并存，前端要写两套解析。
- 修法：补两个 handler 转成统一信封。注意 `RequestValidationError.errors()` 里的 ctx 含 bytes/ValueError 不可 JSON 序列化，需转 str。

**5. tasks 域无 user 维度（多用户化时唯一越权级缺口）**
- `backend/app/services/task_manager.py:36-48`：`AsyncTask` 无 user_id；`backend/app/routers/tasks.py:15-35` 的 get/list 全局读。任务 metadata 里存用户完整章节原文（`routers/market.py:127-135`）持久化在 `backend/.tasks/*.json` 且永不清理。
- 修法：`AsyncTask` 加 `user_id: str = "1"`（默认值保单用户兼容）；`create_task` 调用点（grep 全 backend/app）能拿到用户处传入；tasks.py 按当前用户过滤；market.py 的 metadata 大文本改存 storage 或加 TTL（若时间紧可只标注）。

**6. `/api/analysis` 整个前缀绕过鉴权体系**
- `backend/app/main.py:262` 裸 `app.include_router(_r, prefix="/api/analysis")`，无 `dependencies=`。分析引擎 19 个 REST 路由 + 2 个 WS 全目录 grep `Depends` 零命中，也不走限流规则表（`app/core/ratelimit.py:63-71` 只覆盖 /api/ai、/api/chapters）。
- 修法：挂载时加 `dependencies=[Depends(get_current_user)]`；限流表补分析类 POST。

**7. 容器必崩路径：引擎依赖缺失**
- `backend/requirements.txt` 没有 jieba/opensimplex/scipy，而 `analysis_engine/src/extraction/entity_pre_scanner/phase1.py:56,145`、`src/services/map_layout_service/{landmasses,regions,rivers,terrain}.py` 裸 import——本地能跑纯靠开发者机器残留包，容器里 ImportError。
- 修法：requirements.txt 加 `jieba==0.42.1`、`opensimplex`（稳定版）、`scipy>=1.13`。

**8. 坏 import 实弹：一调用即 500**
- `backend/analysis_engine/src/api/routes/novels.py:106` `from app.services.text_model import get_text_model_config`——该函数不存在（text_model 导出的是 `build_text_config`）。位于 style-extract 端点函数体内，惰性 import 一调用即炸。
- 修法：读 novels.py:100-140 弄清用途，改成 `build_text_config` 的正确调用形态（可能需要 db + endpoint 参数）或走 `main_app_bridge.fetch_active_text_endpoint` 同源路径。

**9. 删除 `backend/lazilynovel.db`**（16MB 六月陈旧 SQLite，git 未跟踪，`.env.example` 已不再推荐 SQLite 路径）。

### P1 — 明确技术债

**10. 章节快照双实现收敛**
- 规范实现在 `backend/app/services/chapter_text.py`（含去重+30 秒限频+100 条上限，签名支持 `throttle` 参数——数据层 agent 已铺好）。
- `backend/app/services/conversation_tools/writing.py:158` 还有一份 `_snapshot_revision`（无去重无限频），调用点 264/547/868 行。把这三处改为调用 chapter_text 的规范函数，AI 写入场景行为保持不变（用 throttle=False 或对齐原行为）。

**11. AI 对话 SSE 内 SessionLocal + 吞错**
- `backend/app/routers/ai_conversations.py` 仍有 2 处 gen 内 `SessionLocal()`。原则：进入 gen 前取数成 dict 并关 session；流结束后用**新的短生命周期 session** 落库；事件循环内 DB 调用走 `asyncio.to_thread`。
- 同文件 `send_message`（179-654 行，476 行）有 4 处 `except Exception: pass`（L353/374/398/434），至少改成 `logger.warning`。

**12. 前端 strict 未开 + any 治理**
- `frontend/tsconfig.app.json:31-34`：注释"完整 strict 待 stories.ts / WritePage.tsx 大文件重构后再开启"已过时（WritePage 已是 567 行壳）。开 `noImplicitAny` + `strictNullChecks`（若 strictNullChecks 错误 >150 处可先只开 noImplicitAny 并记录错误分布）。
- 52 处显式 `any`（非测试代码）：重灾区 `AssistantChatPanel.tsx` 9 处（275/313/358/375/430/592/663/683/716）、`App.tsx:409-411`（`nav.setChapters((prev: any)`）、`useChapterCRUD.ts:79`。改 unknown + 收窄。

**13. 类型双轨**
- 同一后端的 Chapter/ChatMessage 在 `src/lib/api/chapters.ts:4,12` 与 `src/analysis/api/types.ts:16,598` 各手写一份。让 analysis 侧 re-export lib/api 的类型。（api.ts 已删，此项是剩余的类型收敛。）

**14. persist.ts 迁移验证**
- `frontend/src/lib/persist.ts` 已建，但 45 个 localStorage 调用点（20+ 文件，Top3：MarketFlow.tsx 11 处、useStoryNavigation.ts 6 处、GenWizardModal.tsx 5 处）是否已迁未验证。保持 key 字符串不变只换读写入口。

**15. 路由前缀纪律**
- `/api/stories/*` 散布 16 个文件、`/api/chapters/*` 散布 6 个（ai.py/chapters.py/graph.py/refs.py/audio.py/volumes.py 用 `prefix="/api"` 再写全路径）。`routers/__init__.py:31-63` 的 ALL_ROUTERS 顺序约束注释经 AST 验证大部分是迷信（当前无真实同形冲突）。
- 修法：子资源统一挂 `prefix="/api/stories"`（outlines/craft/style/analysis 已是正确示范）；加一条单元测试断言"参数路由不得注册在同形字面量路由之前"。

**16. ownership 三种写法并存**
- deps 依赖（多数路由）、路由级依赖（memory_corrections.py:16）、手写 query 过滤（ai_conversations.py:138/160、script_writing.py:160/215/393、general_drafts.py:83）。为 AiConversation/GeneralDraft/ScriptStory 补 `get_owned_*` deps 依赖，禁新增手写过滤。

**17. 分析引擎"伪独立"收敛（可分期）**
- 7 处 sys.path hack（main.py:82/211、stories.py:602、ai.py:980、market.py:271、memory_facts.py:27、writing.py:134、anchors.py:105）→ 收敛到单点 `app/services/analyzer_gateway.py`。
- 顶层包名 `src` 易撞名 → 改名 `analysis_engine` 包 + editable install，或反向承认现实删掉 pyproject 和 `src/api/main.py` 死外壳。
- 引擎路由 chat.py:18-47 硬编码 `/api` 前缀，挂载后实际路径 `/api/analysis/api/novels/...`（前端无人调用，删或修）。
- `pyproject.toml` 幽灵依赖（chromadb/sentence-transformers/anthropic 等已不用）清理。
- `memory_facts.py` 的 `except Exception: return set()/[]`（53-56、79-82 行）至少加 logger.warning。

**18. conftest 迁移对齐冒烟测试**
- `backend/tests/conftest.py` 用 create_all 绕过 Alembic，模型与迁移漂移无人发现。加 skip 标记的 Postgres 冒烟测试骨架（空库跑 alembic upgrade 后对比 Base.metadata）。

**19. CI 缺口**
- `.github/workflows/ci.yml` 已有修改但需复核：ruff 是否仍只 `--select F`（自家 ruff.toml 从未生效）、有无 pip-audit、有无 concurrency 组、frontend job 是否 lint→test→build 顺序。

### P2 — 改进项（有余力做）

**20. 文档修正**（当前会主动误导接手者）：
- `ARCHITECTURE.md:10,68`：仍写 Chroma 本地文件（实为 pgvector，迁移 `a7f3e9d2c1b5`）；路由/服务数量（21/25）过时（实际 30 router 文件 / 40+ service）；`main.py:76,206` 注释同样漂移。
- `pytest.ini:12` integration marker 全仓零使用。
- `.env.docker` 若仍有 NEO4J_* 变量段删除。
- `config.py`：`storage_backend: "local"|"s3"` 承诺了不存在的实现；`minimax_api_key` 应 SecretStr；prod 校验补 reload=False 断言与弱密钥黑名单（"change-me" 现在能通过校验）。

**21. 性能长尾**：AI 聊天历史全量懒加载（ai.py:186-198 先 .all() 再逐章 for m in ch.messages，500 章书每条消息约 500 查询）；analysis_results.payload / chapter_revisions 无保留策略。

**22. 上帝文件拆分**（Wave 2 未开工）：`conversation_tools/writing.py` 1154 行（按"写前上下文/写入执行/写后同步"三拆，`_after_write_sync` 单函数约 240 行）；`blueprint_service.py` 1007 行（schema/生成/演进三拆，addon 正名）；story_service ⇄ blueprint_service 循环依赖（blueprint_service.py:21 模块级 import，story_service.py:387 附近函数内回 import）靠延迟 import 拆雷——把 `normalize_blueprint/empty_blueprint` 纯函数下沉独立模块斩断环；routers 函数级延迟 import 共 149 处。

**23. 前端剩余**：`AssistantChatPanel.tsx` 1289 行 21 useState 新巨石（按会话列表/消息流/工具步骤/子弹窗拆 hook，参照 `useAssistantUIState` 模式）；`NovelMap.tsx` 2402 行（几何算法抽到 analysis/lib）；主应用无 store（RightAssistant 29 个 props、3 种递增数字信号协议，建 storySession + aiEventBus 两个 zustand store）；`components/analysis/`（4 文件）并入 `src/analysis/`；13 个 Modal 收敛到 AppModal。

**24. embed 维度守卫**：pgvector 列固定 1024 维（迁移 a7f3e9d2c1b5:33,43），用户激活 1536 维 OpenAI embedding 端点时 upsert 被拒——写入前校验维度一致，不符给业务错误"需重建索引"。

---

## 三、验证命令（改动后必须全过）

```bash
# 后端
cd backend
python -m pytest -x -q          # SQLite in-memory，254 个测试
ruff check app/ alembic/
alembic upgrade head            # 需本地 Postgres；新迁移必须真实验证

# 前端
cd frontend
npm run build                   # tsc + vite
npx vitest run
npm run lint

# 容器
docker compose config
```

## 四、上下文备忘

- 评审报告全文（含每条问题的完整证据链）在本会话历史中；本文档第二节每条已带文件:行号，可直接定位。
- 用户的既定偏好：**结构性修复，不缝缝补补；做事自主不要反复确认；cookie 泄露一项明确跳过**。
- 修复工程全程未 commit；接手者完成一个批次后建议按主题分别 commit（数据层 / 后端 / 前端 / 文档）。
- 迁移链当前 head：`a7f3e9d2c1b5_pgvector_embeddings`（新增迁移挂它后面，勿分叉）。

---

## 追记（2026-09-04）：类型收敛结论修正

本文件早前建议「让 analysis 侧 re-export lib/api 的 Chapter/ChatMessage 类型」。
**实测勘查后此建议作废**：两边同名类型是同一后端表（chapters / 分析问答消息）
在不同 API 视图下的 DTO，字段完全不同（写作侧 story_id/chapter_number/novel_content，
分析侧 novel_id/chapter_num/analysis_status），属于同名异义，不可合并。

已实施（commit 21a6d18）：analysis 侧改名 `AnalysisChapter` / `AnalysisChatMessage`，
`analysis/api/types.ts` 顶部有警示注释。`AnalysisTask` 同义不同精度（lib 宽 /
analysis 严），有意保留双份。
