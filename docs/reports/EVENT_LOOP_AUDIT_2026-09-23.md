# 事件循环治理审计（2026-09-23）

## 结论

后端路由里**不再有"随正文长度线性放大"的同步 IO 跑在事件循环上**。原先在
`async def` 里直接执行的 ORM 读（整章正文 / 全书章节表 / 长对话历史）已搬到线程池：共
**11 个路由文件口径下 27 处调用点**，读到的数据口径一字未变，行为由 17 条承重用例
（`backend/tests/test_event_loop_offload.py`）钉住。

审计脚本 `backend/scripts/check_event_loop_blocking.py` 可随时复查（当前 0 命中）。
它比人工 grep 靠谱：第一轮人工排查漏掉了 `ai.py` / `analysis.py` / `blueprint.py`
里 4 处「读整章正文」的路由，是脚本按 AST 读 `*.novel_content` / `*.messages`
抓出来的——**这 4 处已一并修掉**（见下表末尾四行）。

## 为什么值得搬

`async def` 路由体里的**同步** SQLAlchemy 读会阻塞整个事件循环：一个用户打开
写作页（要读前一章 5000 字正文做上下文）期间，同进程所有其他请求都在排队。
章节正文是这里最大的变量——单章几千字、全书几十万字，读取耗时随内容线性增长，
而这类"写作上下文 / 交付核对 / 大纲检查 / 记忆同步"正是最常被点的路径。
单机单 worker 部署（`docker-compose` 与 `start.command` 均为单进程 uvicorn），
一旦这里堵住没有别的 worker 兜底。

## 判定规则

搬进线程池的门槛是「**同步函数 + 读的数据量随内容增长**」：

1. 同步 ORM / 文件 / zip 解析 → `await asyncio.to_thread(fn, ...)`；
2. 被搬的函数**自开 Session**（`SessionLocal()` + `try/finally close`），
   不持有请求级 `db`——请求结束即回滚关闭，跨线程复用会拿到已失效的连接；
3. 只把**纯标量**（story_id / chapter_id / 章号列表）带过线程边界，ORM 实例不跨界（避免 detached instance）；
4. 路由签名里的 `db: Session = Depends(get_db)` 若搬完不再用到，就删掉，避免"看起来还在用请求 session"的误导。

## 已搬走的清单

| 文件 | 端点 | 搬走的同步函数 | 为什么 |
| --- | --- | --- | --- |
| `analysis.py` | `GET /api/chapters/{id}/writing-context` | `_collect_writing_context` | 读最近章节正文 + 摘要，写作页每次打开都走 |
| `analysis.py` | `GET /api/stories/{id}/character-snapshot` | `_find_last_appearance` | 倒序扫全书正文找角色最后一次出场 |
| `analysis.py` | `GET /api/stories/{id}/character-presence` | `_match_character_presence` | 每个角色各扫一遍全书正文 |
| `chapters.py` | `POST /api/stories/{id}/contract-check` | `_contract_check_sync` | 逐章读正文核对交付清单（零 LLM，但读全书） |
| `graph.py` | `POST /api/stories/{id}/chapters/{cid}/build-graph` | `_chapter_number_for_graph` | 单章同步前的章号/空章判定 |
| `graph.py` | `POST /api/stories/{id}/volumes/{vid}/build-graph` | `_volume_chapter_bounds` | 投影出该卷首尾章号，原先是把该卷章节全查出来 |
| `graph.py` | `GET /api/stories/{id}/memory-chain` | `_written_chapter_numbers` | 要"写了正文的章号"，原先是逐章读一遍内容判空 |
| `graph.py` | `POST /api/stories/{id}/memory-chain/backfill` | `_written_chapter_numbers` | 同上 |
| `outlines.py` | `POST /api/stories/{id}/outline/check` | `_collect_written_chapters` | 收全书已写章节「第N章《标题》：前600字」喂提示词 |
| `outlines.py` | `POST /api/stories/{id}/outline/generate` | `_save_generated_outline` | 生成后落库（同步写，不该占循环） |
| `import_export.py` | `POST /api/stories/import` | `_import_story_sync` | zip 解析 + 建书建章 + 图片落盘，全程同步 |
| `script_writing.py` | `POST /api/scripts/stories/{id}/outline/stream` | `_collect_source_material` | 读源作品简介/角色设定/前 10 章摘录 |
| `script_writing.py` | `POST /api/scripts/stories/{id}/episodes/{ep}/stream` | `_save_episode_body` | 每集生成完落盘正文 |
| `script_writing.py` | 骨架/进度落库 | `_save_script_outline` / `_write_script_progress` | 生成过程中的进度锚点与五件套落库 |
| `ai_conversations.py` | `POST /api/conversations/{id}/messages` | `_fetch_recent_messages` / `_find_chapter_id` / `_save_assistant_message` / `_set_conversation_title` | 事件循环内所有 DB 调用统一走 `to_thread` + 短生命周期 session（流式回复期间循环不能被写库卡住） |
| `ai.py` | `POST /api/chapters/{id}/generate-novel` | `_load_chapter_history` / `_persist_generated_novel` | 章节对话可能几十轮；生成的正文是整章体量，落库同样不该占循环（响应前用 `db.refresh` 取回落库后的行） |
| `analysis.py` | `POST /api/chapters/{id}/writing-context/summarize` | `_load_summarize_targets` / `_save_chapter_summary` | 读整章正文 + 去标签 + 数字数，都在库里线程做完再 await LLM；摘要复用判定（取最早那条）口径不变 |
| `stories/blueprint.py` | `GET /api/stories/{id}/anchors-preview` | `_previous_chapter_ending` | 上一章整章正文的读 + 去标签，随正文长度放大 |
| `stories/blueprint.py` | `POST /api/stories/{id}/chapters/{n}/quality` | `_chapter_plain_body` | 五维打分的整章正文读 + 去标签；章节不存在 / 空正文两种返回语义保留 |

配套改动：`graph.py` 的 `_written_chapter_numbers` 改为**先按投影取章号，再只读非空章节**，
避免为了判空把整本书正文搬进内存；`contract-check` 的章节号过滤下推到 SQL。

## 刻意没搬的（及理由）

- **同步 `def` 路由**：FastAPI 本来就丢线程池，无需 `to_thread`。典型如
  `thumbnails.manga_thumbnail`（PIL 缩放出图）——它已经是 `def`，搬进 `async def` 反而更差。
- **真异步 IO**：LLM 调用（`complete_chat` / pydantic-ai 流）、`httpx.AsyncClient`
  抓取，本身就是 await，不占线程。
- **有界的小 CPU 工作**：正则、JSON 序列化、几百字的提示词拼装，量级恒定（不随正文增长），
  只为它切线程反而是额外开销与竞态来源。
- **静态文件 / `StaticFiles` 挂载**：框架自己处理。

审计脚本：`backend/scripts/check_event_loop_blocking.py`——按 `ast` 遍历所有 `async def` 路由，
命中两类：① 关键字（同步网络 / 本地文件与归档 / PIL / 压缩）；② 属性读
`*.novel_content` / `*.messages` / `*.plot_blocks`（**只算读**：`x.attr = v` 这类赋值目标不算，
写正文是保存路由的事）。已经出现 `to_thread` 的函数直接跳过。
当前 0 命中；上一轮它报出的 4 处（`ai.py` / `analysis.py` / `blueprint.py`×2）已修。

## 验证

- `backend/tests/test_event_loop_offload.py`：17 条承重用例，覆盖每个被搬动端点的**出参口径**
  （不是断言"用了 to_thread"，而是断言搬完之后仍读到同一批数据）：
  写作上下文带摘要、交付核对跳过空章且支持章号过滤、大纲检查提示词里含已写正文、
  按卷同步的章号边界、单章同步跳过空章 + force、跨作品章节 id 拒绝、角色最后出场章号、
  角色快照倒序命中并去 HTML；第二批补 8 条：写前预览把上一章结尾（纯文本）喂进锚点组装、
  第 1 章无上一章不报错、五维打分读到无标签正文、空章与不存在章节的返回语义不混、
  摘要第二次点击复用缓存不重烧 token 且落库、章节 id 越界报错、从对话生成正文写入章节并留记录、
  导入章节拒绝生成。
- 全量：`pytest -ra` → **610 passed, 20 skipped**（skip 均为需真实 PG 的用例）；
  `ruff check app/` → 0 违规。

