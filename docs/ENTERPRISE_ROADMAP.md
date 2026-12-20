# 企业级化路线图（2026-09-04 全面勘查）

> 勘查方式：前端/后端两路并行代码勘查 + 三大链路横切抽查。
> 前提：架构骨架问题已在 2026-09-03/04 的 12 个提交中解决（依赖单向、
> API 基建收敛、上帝模块拆分、golden set 回归）。本路线图只讲**剩余差距**。

## 总评

**企业级骨架已经齐了**：统一 AppError 异常体系 + 全局 handler（`{"error":{code,message,detail}}`）、结构化日志（request_id/user_id 上下文）、统一 API client（request/streamSse + ApiError）、类型安全优秀（`as any` 实质 0、`@ts-ignore` 0）、测试保护网 298 后端 + 87 前端。

**真正的差距不是"缺基建"，而是三类一致性缺口**：
1. 抽象已建但采用率低（前端：errors/persist/streams 三个工具建好了，旧代码和部分新代码没在用）
2. 两层风格并存（后端：40+ 处自开 Session 绕过请求事务；引擎 100+ 处裸 HTTPException）
3. 关键链路零测试（47 个 service 约 24 个零单测，含扣费和写作核心）

## P0 —— 正确性与钱（建议下一批就做）

| # | 问题 | 证据 | 动作 |
|---|------|------|------|
| 1 | ~~40+ 处自开 SessionLocal~~ **需分类对待**（2026-09-04 复核修正）：usage_tracker 的自开是**有意的独立短事务**（fire-and-forget 计费不应挂在请求事务上，已补 8 个单测锁定语义）；conversation_tools/writing 的自开在请求链路内、确属事务缺口，但改造需先穿透调度链传 db——单独一批做，不与机械项混批 | tool_create:43 等写链 | 先勘查调度链 db 生命周期，再决定注入方案 | 勘查后分批 |
| 2 | **关键链路零测试**：usage_tracker（扣费）、chapter_writer（写作核心）、chapter_text、script_service、manga_jobs | tests/ 无对应文件 | 每个补核心路径单测（mock LLM），扣费优先 |
| 3 | **裸 RuntimeError 30+ 处**（conversation_tools/writing、tts、audiobook 等）→ 全局兜底变 500 INTERNAL_ERROR，前端拿不到业务码 | tool_revise:32,38…；tts_service:68,114 | 换成 AppError 子类（BadRequest/Conflict），机械替换 |

## P1 —— 一致性收口

| # | 问题 | 证据 | 动作 |
|---|------|------|------|
| 4 | **streams.ts 覆盖面没跟上**：回调式封装只包了 aiAssist/aiChat/aiInlineComplete 3 个流，genOutline/genMaterials/genChapter/script 4+ 个新流还在手写 for-await（delta/error/abort 模式重复 23 处，MarketFlow/GenWizardModal 各一套） | lib/api/streams.ts 现状 | 把 4 个流补进 streams.ts，两处大组件改用 |
| 5 | **toast 错误样板 33 处**（`err instanceof Error ? err.message : '未知错误'` 手写）——lib/errors.ts 的 errorMessage 已存在且 12 文件在用 | grep toast.error | 全量替换为 errorMessage；顺手建 `toastApiError(err, title)` |
| 6 | ~~CHAPTER_WORD_MIN/MAX 两处定义且取值不同~~ **已核实为同名不同义**：story_service 的 500/20000 是用户设定 clamp 范围，chapter_writer 的 1500/3000 是写作默认目标——非 bug，是命名陷阱 | 已修（2026-09-04）：改名 `BIBLE_WORD_COUNT_*` / `WRITER_WORD_TARGET_*` 并互加警示注释 | ✅ |
| 7 | **超时散落 ~25 处**（300/600/180/240/120/90/60/30s 无规律） | chapter_writer/outline_service/blueprint_*/tts/ai | settings 集中配置 + 按链路分级 |
| 8 | **引擎 routes 100+ 处裸 HTTPException**，丢失业务 code（虽被主应用 handler 包成 envelope，但语义码全丢） | engine routes/* | 换 AppError（AppError 族下沉 shared/exceptions.py，app/exceptions re-export 保持兼容） | 进行中 |
| 9 | **persist.ts 采用率**：LS_KEYS + ls* 封装仅 7 文件在用，裸 localStorage 散落（marketDraft 等裸字符串 key） | grep localStorage.setItem | 裸 key 收敛进 LS_KEYS |

## P2 —— 择机（避免过度工程）

| # | 问题 | 说明 |
|---|------|------|
| 10 | 分页/过滤/排序 7+ 服务手搓 | 抽 pagination helper，随 touch 到时顺手改 |
| 11 | 大文件：MarketFlow 1489 / GenWizardModal 1115 / EncyclopediaPage 1077 / WorkflowPage 1045 等 12 个 | 随功能改动顺势拆（如今天拍板页已拆出 PlanParamsBar/PlanGenPanel），不做专项 |
| 12 | asyncio 事件循环上跑同步 SQLAlchemy（manga_jobs、ai_conversations） | 单用户低并发收益有限；高并发化时用 run_in_threadpool |
| 13 | 计费模型结构差：主应用 UsageLog 结构化（kind/provider/model/tokens）vs 引擎 AnalyzerUsageEvent 弱结构化（event_type+metadata_json） | 引擎成本可视化已在用，先不动；要做跨域账单时再对齐 |
| 14 | 引擎 `_sse`（world_structure 内部）与主应用 `sse_event` 两套 | 事件语义不同（stage/message vs delta/done），保持现状，在 ADR 记选型原则 |

## 复用机会清单（已建成的轮子，先学会用）

1. `lib/errors.ts` errorMessage —— 全部 catch 展示的统一出口
2. `lib/persist.ts` LS_KEYS + lsGet/lsSet/lsRemove —— 一切 localStorage 操作
3. `lib/api/streams.ts` 回调式流 —— 所有 SSE 消费的唯一形态（需先扩覆盖面）
4. `lib/api/client.ts` request/streamSse/ApiError —— 一切 HTTP（已收敛 ✓）
5. shared/ —— 一切共用的配置/模型/定价（已收敛 ✓）
6. TaskManager vs 直 SSE 的选型原则（建议补 ADR）：**快交互（用户盯着等）用 SSE；可离开的长任务用 TaskManager**；分析引擎的 WS 双向对话单独一类

## 明确不做

- 通用 Repository 层抽象（store 模式已一致，抽象只为炫技）
- 三套生成基建强行合一（场景不同，见上选型原则）
- 单用户 → 多用户改造（产品决策，见 AUTH_DECISION.md）
- 冻结区重构（ADR-0002）

## 建议节奏

P0 三项 ≈ 2-3 个工作日（#1 最大，可按模块分批）；P1 ≈ 1-2 天（#8 面最大可脚本化）；P2 随 touch 顺手。全部完成后，这个代码库的"企业级"就不是口号而是可审计的状态。
