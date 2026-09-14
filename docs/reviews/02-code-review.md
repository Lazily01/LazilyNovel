# 代码审查报告

> 维度：代码质量（双子系统边界 / service 层 / 抽象泄漏 / 一致性 / 技术债热点 / 未提交改动）
> 方法：codegraph 结构化探查（索引已 sync），未逐文件漫游；未改动任何代码。
> 注：部分任务描述与实测不符处，以代码为准（如 ORM 模型实际在 `backend/shared/models/analyzer.py`，单用户常量在 `core/constants.py:6`）。

## 一句话结论

架构边界整体是干净的（引擎只读主表、经桥接统一剥 HTML、自定义异常层统一），但**「HTML→纯文本」在 5 处各自实现且行为已漂移**是最该立刻收敛的真问题；service 层呈「按能力加文件」式膨胀，缺统一归口；未提交改动（含 31 文件）经核查为改进，未引入新坏味道。未发现 P0 级（崩溃/数据损坏/越权）问题。

## 关键发现

### P1 — HTML→纯文本实现重复 5 套，行为漂移（一致性 / 正确性风险）
- `backend/analysis_engine/src/db/main_app_bridge.py:47` `def html_to_plain`
- `backend/app/services/chapter_text.py:27` `def html_to_text`（docstring 第 1–4 行声称「全项目唯一实现」）
- `backend/app/services/chapter_quality.py:165` `def html_to_plain`
- `backend/app/services/script_service.py:89` `def html_to_plain`
- `backend/app/services/writing_context.py:26` `def html_to_plain`

证据与差异：
- `chapter_text.html_to_text` 额外处理 `<tr>` 标签并 `re.sub(r"[ \t]+\n","\n")` 规整；`main_app_bridge.html_to_plain` 处理 `<li>/<blockquote>` 但不处理 `<tr>`、实体用 `.replace` 链。各副本块级标签集合、空白规整、实体处理均不一致。
- `chapter_text.py` 自述「历史上有 3 处各自实现且行为不一致（conversation_tools 版会丢 HTML 实体、`<br>` 不换行）」——但仅收敛了 3 处，其余 4 处 `html_to_plain` 仍游离，docstring 的「唯一实现」与事实不符。

为什么是问题：同一章正文在不同功能（字数统计、脚本生成、引擎剥离、写作上下文）会得到不同的纯文本，导致**字数口径不一致、LLM 喂料偏差、回归 bug**。属典型「复制粘贴后漂移」。

建议：将 `html_to_plain/html_to_text` 统一为 `shared/` 或 `app/utils/` 单一实现，5 处改为调用方；修正 `chapter_text.py` 误导性 docstring；补一个跨实现的黄金测试。

### P1 — service 层「按能力加文件」式膨胀，命名/职责重叠
证据（均来自 `backend/app/services/`）：
- 蓝图族：`blueprint_service/`（包，1265 行）+ `blueprint_init.py`（5 符号）+ `blueprint_service_addon.py`（216 行，仅被 `routers/stories/blueprint.py` 与 `story_bootstrap.py` 2 处引用）。`_addon` 命名表明「补功能就新建文件」而非并入包。
- 章节族：`chapter_quality.py`(38) / `chapter_text.py`(16) / `chapter_writer.py`(25) 各自为政。
- 脚本族：`script_service.py`(10) / `script_writer.py`(15) / `script_quality.py`(20)。
- 记忆族：`memory_facts.py`(828 行中枢) / `memory_inject.py`(`build_memory_injection`)。
- 规则族：`mode_rules.py` / `narrative_rules.py` / `deai_rules.py`。

为什么是问题：新能力无统一归口，相似概念散落多文件，新人难定位；`_addon`/`_init` 后缀是未完成的重构痕迹。属可维护性 P1/P2，暂未造成线上故障。

建议：以 `blueprint_service`、`chapter_*`、`script_*` 为doms归并小文件进对应包；删除 `_addon`/`_init` 游离文件，能力直接进主包；建立 service 命名公约（实体_动作）。

### P2 — `text_model.py` 大模块高扇入（技术债热点）
- `backend/app/services/text_model.py` —— 860 行 / 34 符号 / 被 **41 文件**依赖（`codegraph impact` 显示 61 受影响符号）。

为什么是问题：OpenAI+Anthropic 双协议、配置构造、重试、流式解析全挤在一个文件。任何签名/行为改动涟漪到 41 个调用点，回归风险高。

建议：按协议拆 `openai_client` / `anthropic_client`（引擎侧 `src/infra/` 已有同类拆分可借鉴），`TextModelConfig` 数据类与 `build_text_config` 保留门面；当前实现质量尚可，无需重写，重在拆文件降扇入。

### P2 — 双子系统事务边界策略不一致（一致性）
- 主应用 router 用请求级同步会话：`db: Session = Depends(get_db)`（`routers/chapters.py:54` 等），事务随请求起止。
- 引擎 store 用「每函数自建会话」：`async with async_session() as session:`（`src/db/*.py` 一致如此，如 `chapter_fact_store.py`、`analysis_task_store.py`）。

为什么是问题：同一进程两套会话/事务模型，跨子系统操作无法共享事务；引擎侧 `create_task_if_idle` 用 `with_for_update()` 锁行（`analysis_task_store.py` 未提交 diff）做并发控制，但主应用侧无对应纪律，长期易出「半成功」状态。

建议：文档化两种边界的适用场景；主应用写路径统一走 DB 层而非 router 内联 `db.query().filter()`（见下条）。

### P2 — router 内联 DB 查询（抽象泄漏，局部）
- `routers/chapters.py:56` `db.query(Chapter).options(selectinload(...)).filter(...).order_by(...).all()` 直接在路由层拼查询。
- 但项目已意识到此问题：`chapters.py:47-48` 注释说明版本历史常量已收敛到 `services.chapter_text.snapshot_chapter_revision`，且 router 转调 `chapter_text` 的 `strip_html_tags/count_content_words/snapshot_chapter_revision`。

为什么是问题：CRUD 级内联可接受，但复杂查询留在路由会重复且难测。属渐进改善中，标 P2 提示收尾。

建议：将非平凡查询抽成 `story_service`/`chapter_text` 的查询方法，router 仅做参数校验+调用+序列化。

## 值得肯定

1. **边界干净**：引擎经 `main_app_bridge.py` **只读**主应用表（其 `__all__` 仅 `fetch_*`/`html_to_plain`/ID 转换），全部 `insert/update` 落在 `analyzer_*` 自家 store（`codegraph query "insert"` 在 engine 侧命中均为引擎表）。无「引擎绕过模型层直写主表」的抽象泄漏。
2. **挂载点单一**：`app/core/analysis_engine.py` 统一 `ensure_analysis_engine_importable()` 注入业务能力与 sys.path，避免各调用点手写 Path 拼接（被 13 处复用）。
3. **异常层统一**：`app/exceptions.py` + `app/utils/llm_json.py` 自定义异常被 router 普遍采用（`ai.py`/`chapters.py` 均 `from app.exceptions import BadRequest, Conflict...`），而非散落 `HTTPException`。
4. **未提交改动为净改进**：引擎 `analysis_task_store.create_task_if_idle` 用行锁串行化任务启动（正确并发修复）；`chapter_fact_store.get_all_scenes` 由 `chapter_id`(主键) 改为 `chapter_num`(读者视角) 并 `dict(scene)` 避免改原列表——均属正确性提升，未引入坏味道。前端 diff 扫描无 `console.log`/`:any`/`TODO` 噪声。
5. **收敛意识**：`chapter_text.py` 主动收编历史重复、docstring 记录漂移史，说明团队有去重意图（只是未做全）。

## 存疑 / 需人工确认

1. **鉴权未真正启用**：`backend/app/core/constants.py:6` `SINGLE_USER_ID = 1`，`app/deps.py` 据此返回固定用户，`get_current_user` 依赖形同虚设。属安全姿态问题，非代码坏味道，但是否符合当前部署预期需产品/安全确认。
2. **`blueprint_service_addon.py` 是否应并入 `blueprint_service/` 包**：当前仅 2 处引用，疑似重构遗留。
3. **`chapter_text.py` docstring 称「全项目唯一实现」与实际 4 处 `html_to_plain` 并存矛盾**——需确认是 docstring 过期还是去重未完成。
4. **ORM 模型位置与任务描述不符**：实测在 `backend/shared/models/analyzer.py`（21 张 `analyzer_*`），而非描述的 `app/models/analyzer.py`。请核对文档/ADR 是否已同步，避免新成员误用 `app.models`。
