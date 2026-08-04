"""系统级路由：首页统计 / 公告 / 图谱诊断。

旧的 /api/test-connection/* 已废弃（被 /api/users/me/llm-endpoints/{id}/test 取代）。
"""
from __future__ import annotations

import datetime
import logging
import time
from dataclasses import dataclass, field, asdict

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.deps import get_current_user, get_db
from app.models.chapter import Chapter
from app.models.story import Story
from app.models.user import User
from app.models.writing_log import WritingLog
from app.models.writing_goal import WritingGoal

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api", tags=["system"], dependencies=[Depends(get_current_user)])


# ─── 首页统计 ────────────────────────────────────
@router.get("/stats/dashboard")
def get_dashboard_stats(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    chapters_q = db.query(Chapter)
    stories_q = db.query(Story)
    if not user.is_admin:
        chapters_q = chapters_q.filter(Chapter.user_id == user.id)
        stories_q = stories_q.filter(Story.user_id == user.id)
    chapters = chapters_q.all()
    total_chars = sum(len((c.novel_content or "").strip()) for c in chapters)

    today = datetime.date.today()

    # 从 writing_logs 查询真实数据
    logs_q = db.query(WritingLog).filter(WritingLog.user_id == user.id)

    # 今日字数
    today_log = logs_q.filter(WritingLog.date == today).first()
    today_chars = today_log.chars_written if today_log else 0

    # 连续写作天数（从今天往前连续有记录的天数）
    streak_days = 0
    check_date = today
    # 一次性拿出最近 90 天的日志做内存计算
    recent_logs = {
        log.date: log.chars_written
        for log in logs_q.filter(WritingLog.date >= today - datetime.timedelta(days=90)).all()
    }
    while check_date in recent_logs and recent_logs[check_date] > 0:
        streak_days += 1
        check_date -= datetime.timedelta(days=1)

    # 最近 7 天趋势
    weekly_trend = []
    for offset in range(6, -1, -1):
        d = today - datetime.timedelta(days=offset)
        weekly_trend.append({"date": d.isoformat(), "chars": recent_logs.get(d, 0)})

    # 最近 90 天热力图
    heatmap = []
    for offset in range(89, -1, -1):
        d = today - datetime.timedelta(days=offset)
        heatmap.append({"date": d.isoformat(), "chars": recent_logs.get(d, 0)})

    # 写作目标进度
    goal = db.query(WritingGoal).filter(WritingGoal.user_id == user.id).first()
    daily_goal = goal.daily_chars_target if goal and goal.enabled else 0
    goal_progress = round(today_chars / daily_goal, 4) if daily_goal > 0 else 0.0

    return {
        "total_chars": total_chars,
        "today_chars": today_chars,
        "streak_days": streak_days,
        "story_count": stories_q.count(),
        "chapter_count": len(chapters),
        "weekly_trend": weekly_trend,
        "heatmap": heatmap,
        "daily_goal": daily_goal,
        "goal_progress": goal_progress,
    }


# ─── 写作目标 ────────────────────────────────────
from pydantic import BaseModel as _BaseModel


class GoalOut(_BaseModel):
    daily_chars_target: int = 1000
    enabled: bool = True


class GoalIn(_BaseModel):
    daily_chars_target: int = 1000
    enabled: bool = True


@router.get("/goals", response_model=GoalOut)
def get_goals(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    goal = db.query(WritingGoal).filter(WritingGoal.user_id == user.id).first()
    if not goal:
        return GoalOut()
    return GoalOut(daily_chars_target=goal.daily_chars_target, enabled=goal.enabled)


@router.put("/goals", response_model=GoalOut)
def set_goals(
    body: GoalIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    goal = db.query(WritingGoal).filter(WritingGoal.user_id == user.id).first()
    if not goal:
        goal = WritingGoal(user_id=user.id)
        db.add(goal)
    goal.daily_chars_target = max(100, body.daily_chars_target)
    goal.enabled = body.enabled
    db.commit()
    db.refresh(goal)
    return GoalOut(daily_chars_target=goal.daily_chars_target, enabled=goal.enabled)


@router.get("/announcements")
def list_announcements():
    return {
        "notices": [
            {
                "id": 126,
                "title": "🗺️ 图谱构建 UX 重构（E1-E4 已完成）",
                "summary": "产品决策：构建图谱入口从「走向预测」挪到「设定」Tab 顶部状态条（因果关系最清晰）。后端新增按卷构建端点 + 图谱状态查询端点（E1）。新建 GraphStatusBar 组件：3 态显示（未建/构建中带进度/已建带实体数）+ 构建下拉（当前章/当前卷/全量带确认弹窗估算耗时和 token）+ task 轮询（E2）。走向预测面板清理：删掉构建图谱按钮和进度，未构建时显示引导跳转设定 Tab（E3）。写完一章自动增量构建现在带顶部进度条提示，完成后显示「图谱已更新」3 秒消失；不再依赖旧的 localStorage graphBuilt 标志，改用真实 getGraphStatus 判断（E4）。pytest 78/78，TS 0 新错误。",
                "date": "2026-06-19",
                "tag": "重构",
            },
            {
                "id": 125,
                "title": "🧩 WritePage 状态层重构（D3 已完成）",
                "summary": "新建 frontend/src/components/writePage/useAssistantUIState.ts（aiAssistantOpen + mobileAIOpen + 各自 toggle 函数）和 useCharacterPanelState.ts（characters + editingCharacter + pendingDeleteCharacter，保持 localStorage characters:${storyId} 兼容旧用户数据）。WritePage 主体替换原来散在的 5 个 useState + 1 个 useEffect。保守版重构：不动核心编辑器/章节切换/AI 调用状态机（那部分 39 个 hook 互相耦合，无人值守环境硬拆风险大于收益）。✅ TS 0 新错误，pytest 78/78。",
                "date": "2026-06-19",
                "tag": "重构",
            },
            {
                "id": 124,
                "title": "🛡️ 一致性检查上线（D1 杀手 demo 已完成）",
                "summary": "新增 backend/app/services/consistency_service.py + 新端点 POST /api/chapters/{id}/consistency-check：读章节正文 + 故事 world_state（角色/伏笔/关键事件） → LLM 输出严格 JSON 数组（sentence/issue/severity） → 返回结构化结果。新增 16 项 pytest 覆盖 _strip_html / _parse_findings（含 markdown 围栏 / 空数组 / 垃圾输入 / 启发式抠 JSON）/ _format_world_state（含截断保护）。前端新建 ConsistencyPanel：写作页右侧分析 Tab 第一项「一致性检查」NEW 徽标 → 点开后大按钮触发 → 流式 loading → 按严重度分组（high/rose / medium/amber / low/sky）展示 + 复制原句 + 定位按钮（可由父级实现编辑器高亮）。pytest 78/78 通过。",
                "date": "2026-06-19",
                "tag": "杀手功能",
            },
            {
                "id": 123,
                "title": "🪄 AI 工具页 3 件套全部上线（D2 已完成）",
                "summary": "AI 工具页 6 个卡片全部可点。新建 frontend/src/components/aiTools/ 三个独立工具：（1）NameForge 名字工坊 5 类（中式/奇幻/书名/招式/地名）+ 风格 + 数量 + 备注 + 点击单个名字复制；（2）InspirationSeed 灵感种子三阶段（关键词→3 个雏形→展开为完整四幕大纲）+ ===SEED=== 解析；（3）NovelSplitter 拆书工具快速版/深度版双档 + 5 万字截断保护 + markdown 报告。三者全部复用 streamAIAssist 端点（0 行 backend 代码新增），用户已配置的 LLM 端点自动生效。AI 工具页运行态新增「无故事依赖」分支，对应 split/inspiration/name-forge 三个工具。TS 0 新错误。",
                "date": "2026-06-19",
                "tag": "新功能",
            },
            {
                "id": 122,
                "title": "🛡️ 全部端点 schema 化（D4 已完成，27/27）",
                "summary": "继 G3 改的 6 个，再扫掉剩余 21 处 await request.json()。新增 schemas/graph.py（GraphSearchIn / InsightForgeIn / SimulationIn / InterviewIn / ReactChatIn / CharacterEnrichIn / CharacterBatchEnrichIn / ForeshadowingStatusIn）+ schemas/refs.py（Base64ImageIn / AssetGroupChapterBindIn / AssetGroupCreateIn / AssetGroupUpdateIn）+ schemas/ai.py 扩展（ImportNovelToChapterIn / MangaScenesIn / CharacterProfilesFreeFormIn）。改造 8 个 router 共 21 处端点。同时清掉 7 个 router 不再需要的 Request import。所有路由模块独立 import 测试通过，pytest 62/62。",
                "date": "2026-06-19",
                "tag": "工程",
            },
            {
                "id": 121,
                "title": "✂️ WritePage.tsx 编辑器配置抽离（G2 已完成，保守版）",
                "summary": "WritePage.tsx 1124 → 1062 行（减 62 行）。新建 frontend/src/components/writePage/editorConfig.ts，把 4 类「编辑器引擎层」常量与工具抽出：editorExtensions（StarterKit / Placeholder / CharacterCount / InlineSuggestion）、editorProps（handleDOMEvents + attributes）、computeSelectionRect 纯函数、EditorInstanceBridge 桥接组件。WritePage 主体专注业务状态与 UI 编排，编辑器层独立可被未来 LightweightEditor 等组件复用。零行为变更：常量与无状态函数搬家，39 个 hook 调用一个不动（避免破坏复杂状态机）。完整状态层重构留给后续单独 PR。✅ TS 0 新错误。",
                "date": "2026-06-19",
                "tag": "重构",
            },
            {
                "id": 120,
                "title": "💬 AI 对话 Tab 接 backend SSE（G4 已完成）",
                "summary": "AssistantChatPanel.send() 从 setTimeout 占位回复改为真实 streamAIAssist 流式调用。把对话历史（最多近 8 条）+ 引用片段 + 当前章节正文（最多 6000 字）打成 prompt context，用户输入作为 text，复用 /api/ai/assist 端点不动 backend。流式 delta 实时填充消息冒泡（用户能看到 AI 边写边出字）；新增「停止」按钮（StopCircle 红色），sending 时点击 .abort() 中断流并标记消息「（已停止）」。组件卸载时也自动 abort 防止内存泄漏。RightAssistant 透传 getChapterContent 给 chat panel。",
                "date": "2026-06-19",
                "tag": "新功能",
            },
            {
                "id": 119,
                "title": "🪄 AI 工具页 V2 接入实际 Panel（G5 已完成）",
                "summary": "AIToolsPage 重写：走向预测/角色推演/角色访谈三个 needsStory 卡片点开后弹「选择故事」步骤 → 选定故事 → 全屏 overlay 渲染对应 PredictionPanel / SimulationPanel / InterviewPanel（从 writePage/ 直接复用，零新代码）。顶栏「返回工具列表」+「换故事」按钮。空故事列表时给「先去新建故事」提示。剩余 3 个工具（拆书 / 灵感种子 / 名字工坊）保留为「敬请期待」占位，等设计确定后补。TS 编译 0 新错误。",
                "date": "2026-06-19",
                "tag": "新功能",
            },
            {
                "id": 118,
                "title": "📝 通用写作页接入 Tiptap（G6 已完成）",
                "summary": "新建 frontend/src/components/LightweightEditor.tsx：基于 novel + Tiptap 的轻量编辑器，复用选区气泡（扩写/缩写/润色/重写）+ prose-write 衬线排版 + 三皮肤；不绑定故事/章节，专为「一份独立稿件」场景。GeneralWritePage 改造：选中模板 → 进入全屏编辑器（带返回按钮 + 清空草稿按钮）。每个模板的草稿独立存 sessionStorage，刷新不丢；防抖 800ms 自动保存。模板卡片在有草稿时显示绿色「有草稿」徽标。模板特定 placeholder（短剧 → 场景 + 对白格式提示，小红书 → 钩子标题 + emoji 提示）。TS 编译 0 新错误。",
                "date": "2026-06-19",
                "tag": "新功能",
            },
            {
                "id": 117,
                "title": "✂️ stories.py 拆分（G1 已完成）",
                "summary": "stories.py 从 863 行 → 388 行（减少 475 行）。所有拆书核心算法（11 个 _ 私有函数 + 章节正则常量 + 中文数字表）抽到新文件 backend/app/services/novel_split_service.py 共 ~430 行：normalize_novel_text / split_novel_chapters / extract_chapters_and_meta / decode_text / text_to_html 5 个公开 API + 一组 _ 内部辅助。router 改为 import 别名调用，行为完全一致。pytest 从 42 项扩到 62 项（split 测试从 6 扩到 26，新增 _cn_to_int / _parse_chapter_number / _is_chapter_title / split_novel_chapters / text_to_html 等覆盖），全绿。",
                "date": "2026-06-19",
                "tag": "重构",
            },
            {
                "id": 116,
                "title": "🛡️ 关键端点改用 Pydantic schemas（G3 已完成）",
                "summary": "新增 schemas/ai.py：AIAssistIn / AIInlineCompleteIn / RegenerateImageIn / ImageCountIn / ColorModeIn / ChapterContentIn。改造 6 个最常用端点的入参从 await request.json() + body.get() 改为 Pydantic 强类型校验：/api/ai/assist、/api/ai/inline-complete、PUT /api/chapters/{id}/content、color-mode、image-count、POST /api/chapters/{id}/regenerate-image。OpenAPI 自动暴露字段、上限、枚举；缺字段或类型错由 FastAPI 直接返回 422，不再走业务代码。剩余 21 处 await request.json() 先不动（多为复杂/批量 payload，后续单独 PR）。pytest 42 项全过。",
                "date": "2026-06-19",
                "tag": "工程",
            },
            {
                "id": 115,
                "title": "📜 鉴权决策文档化（G7 已完成）",
                "summary": "新增 docs/AUTH_DECISION.md：把「代码自我介绍多用户、实际单用户硬编码」的现状摆清楚，给出 A/B/C 三个产品方向 + 各方向具体 checklist + 我的建议（C → B 路径，绝不选 A）。同时在 deps.py 的 _SINGLE_USER_ID 上方加注释指向该文档，未来谁碰这一行前都会看到。不动业务代码。",
                "date": "2026-06-19",
                "tag": "决策",
            },
            {
                "id": 114,
                "title": "🤖 GitHub Actions CI（F5 已完成）",
                "summary": ".github/workflows/ci.yml：PR / push main 时跑 backend + frontend + docker 三 job 并行。dorny/paths-filter 实现「前端没改就跳过 frontend job」省 Actions 配额。Backend 跑 python -m compileall（防止昨天那种中文双引号截断字符串的 SyntaxError 进 main）+ pytest。Frontend 跑 vite build + eslint，tsc 暂用 continue-on-error（等 pre-existing 16 错重构完再阻断）。Docker 跑 compose config + 双镜像 build sanity（不 push）。同步加 dependabot.yml：每周一自动升级 pip / npm / docker / actions 依赖（patch+minor 合并 PR）。",
                "date": "2026-06-19",
                "tag": "工程",
            },
            {
                "id": 113,
                "title": "🐳 应用容器化（F4 已完成）",
                "summary": "新增 backend/Dockerfile（多阶段：python:3.12-slim + 编译 builder + runtime）、frontend/Dockerfile（多阶段：node:20 build + nginx:alpine 托管 + SPA fallback + /api 反代 + SSE 关 buffering）、配套 .dockerignore + nginx.conf。docker-compose.yml 升级：从只有 neo4j 扩展为 4 服务（neo4j + postgres + backend + frontend），用 profiles=[\"prod\"] 让本地开发只起 neo4j。docker compose config 通过。生产部署一行命令：docker compose --profile prod up -d。",
                "date": "2026-06-19",
                "tag": "运维",
            },
            {
                "id": 112,
                "title": "🔒 Graphiti 单例加 asyncio.Lock（F3 已完成）",
                "summary": "novel_graph_service.py 的 get_graphiti() 加了 _graphiti_init_lock + double-check 模式：快路径无锁读已初始化实例；慢路径加锁后再次检查，防止并发首次调用导致的双初始化（重复创建 Neo4j 索引/约束 + 双倍 LLM 资源）。绝大多数调用走快路径不增加开销。",
                "date": "2026-06-19",
                "tag": "并发",
            },
            {
                "id": 111,
                "title": "⏰ datetime.utcnow() 全部消除（F2 已完成）",
                "summary": "Python 3.12 起 datetime.utcnow() 已 deprecated（PEP 594/datetime）。本次替换 7 处使用：manga_jobs.py 6 处 + chapters.py 1 处，统一改用 app.utils.helpers.utc_now()（返回 aware UTC datetime）。chapters.py 的 isoformat 同步去掉手拼的 'Z' 后缀（aware datetime 自带 +00:00）。SQLAlchemy 列虽是 naive DateTime，但 ORM 会在写入时自动剥离 tzinfo，与项目里 foreshadowing.py 的现有写法一致。pytest 42 项全过。",
                "date": "2026-06-19",
                "tag": "兼容",
            },
            {
                "id": 110,
                "title": "🎨 漫画工坊重构：编辑器化（F1 已完成）",
                "summary": "用户反馈：旧版漫画工坊中间塞 ChatPanel 非常割裂。重构方案：删除整个独立的 'editor' view，让漫画工坊与「小说写作」共用同一个 view='write' + WritePage。WritePage 新增 rightPanelOverride prop，漫画模式下右侧栏从「分析/设定/AI对话」三 Tab 替换为 MangaPanel；中间是同一份 Tiptap 超能编辑器（选区气泡、续写、章节列表、皮肤切换全部复用）。useStoryNavigation 新增 mangaMode 旗标。App.tsx 删除了约 130 行旧 editor view 代码（ChatPanel + MangaPanel 拼接 + 移动端 chat/manga tab 切换）。TS 编译 0 新错误。",
                "date": "2026-06-19",
                "tag": "重构",
            },
            {
                "id": 109,
                "title": "✅ pytest 基线 42 项全绿（E2 已完成）",
                "summary": "新增 backend/tests/：5 个文件、42 个用例全绿。覆盖：Fernet 加解密 9 项（含损坏密文降级）、限流滑动窗口 + Quota 解析 14 项（虚拟时钟，确定性）、AppError 体系 11 项（5 类 4xx 子类）、单用户鉴权 deps 3 项、拆书核心算法 _normalize_novel_text 6 项。requirements.txt 加 pytest+pytest-asyncio；新增 pytest.ini + conftest（默认 SQLite in-memory + GRAPHITI_ENABLED=false，无外部依赖即可跑）。",
                "date": "2026-06-19",
                "tag": "工程",
            },
            {
                "id": 108,
                "title": "🔒 TypeScript 渐进 strict（E1 已完成）",
                "summary": "tsconfig.app.json 开启 4 项较安全的 strict 检查：strictBindCallApply / strictFunctionTypes / alwaysStrict / useUnknownInCatchVariables。开启后未引入任何新错误（pre-existing 错误集中在 MangaPanel.tsx + useMangaGeneration.ts，那两个文件后续重构再开 noImplicitAny / strictNullChecks 完整 strict）。",
                "date": "2026-06-19",
                "tag": "工程",
            },
            {
                "id": 107,
                "title": "💬 选区→AI 对话承接闭环（C1+C2 已完成）",
                "summary": "选区气泡新增「询问」按钮，视觉降级（细分割线 + 灰色），区分一次性变换 vs 多轮对话；右侧栏新增「AI 对话」Tab；点击询问 → 自动展开 AI 助手 → 自动切到 AI 对话 Tab → 选中文字以引用气泡形式插入输入框上方。引用 capturedAt 去重，避免 props 引用变化时重复触发。流式接入 backend LLM 留给 V2，先打通交互骨架。",
                "date": "2026-06-19",
                "tag": "新功能",
            },
            {
                "id": 106,
                "title": "📄 通用写作页 MVP（D1 已完成）",
                "summary": "新增 GeneralWritePage：6 个模板卡片（散文/短篇小说/短剧脚本/剧本/公众号/小红书），点击选中后下方进入对应模板的编辑器（V2 接入 Tiptap）。侧边栏 “通用写作” 项现可点击。短剧赛道作为「短剧脚本」模板先存在，待数据验证再决定是否独立 Tab。",
                "date": "2026-06-19",
                "tag": "新功能",
            },
            {
                "id": 105,
                "title": "🪄 AI 工具页雏形（B2 已完成）",
                "summary": "新增 AIToolsPage：6 个工具卡片网格（走向预测/角色推演/角色访谈/小说拆书/灵感种子/名字工坊），独立运行不绑定具体章节。侧边栏 “AI 工具” 项现可点击。当前 V1 是入口 + 占位，V2 复用 PredictionPanel/SimulationPanel/InterviewPanel 组件接入实际工具。",
                "date": "2026-06-19",
                "tag": "新功能",
            },
            {
                "id": 104,
                "title": "🔀 走向预测/角色推演/角色访谈 移出分析 Tab（B1 已完成）",
                "summary": "右侧栏「分析」Tab 现在只保留与当前正文强相关的 4 项：伏笔追踪 / 大纲偏离度 / 时间线 / 情节脑图。三项 Agent 工具不再绑定具体章节，迁移到顶层「AI 工具」Tab，作为独立工具卡片入口（B2 在做）。原 Panel 组件全部保留，不删代码，AI 工具页直接复用。",
                "date": "2026-06-19",
                "tag": "重组",
            },
            {
                "id": 103,
                "title": "📚 文档补齐：README + ARCHITECTURE（A3 已完成）",
                "summary": "根目录新增 README.md（产品介绍、目录结构、快速开始、环境变量速查、prod 启动校验、迁移、Tab 导航说明）和 ARCHITECTURE.md（高层架构图、21 路由 / 19 服务速查、数据模型、鉴权现状、异常体系、限流、Graphiti 集成、SSE 流式、前端架构、皮肤系统、已知架构问题、给新人的读代码顺序）。陌生人 30 分钟能看懂。",
                "date": "2026-06-19",
                "tag": "文档",
            },
            {
                "id": 102,
                "title": "🎨 视觉破窗修复（A4 已完成）",
                "summary": "在 index.css 中补齐 3 个被引用但从未定义的 utility class：manuscript-card（羊皮纸卡片，漫画工坊 + 角色卡片用）、bookmark-button（书签风格按钮）、animate-float-y（上下浮动动画，空状态/loading 用）。三者均与皮肤系统打通：light/sepia/dark 切换下都自洽，不再依赖 !important 硬覆盖。羊皮纸主题不再是空壳。",
                "date": "2026-06-19",
                "tag": "视觉",
            },
            {
                "id": 101,
                "title": "🔐 密钥与配置加固（A2 已完成）",
                "summary": "新增 .env.example 列出全部字段；docker-compose.yml 的 Neo4j 密码改用 ${NEO4J_PASSWORD}；prod 启动校验扩展为拒绝默认 SECRET_KEY / SQLite / CORS * / Neo4j 默认密码 4 类弱配置；新增 SECURITY.md 记录历史泄露与清理流程。",
                "date": "2026-06-19",
                "tag": "安全",
            },
            {
                "id": 100,
                "title": "🧹 工程纪律整顿（A1 已完成）",
                "summary": "清理散落文件：3 个 .db 备份移入 backend/var/backups/，根目录的 backend.log/frontend.log 移入各自 logs/，删除全部 .DS_Store。.gitignore 全面重写：新增 *.bak / *.db.backup / *.log / .tasks/ 等规则；移除导致 ARCHITECTURE.md 等文档无法入库的 *.md 全局忽略；start.command 去除硬编码 pyenv 路径，Neo4j 密码改用 ${NEO4J_PASSWORD} 环境变量。",
                "date": "2026-06-19",
                "tag": "重构",
            },
            {
                "id": 1,
                "title": "欢迎来到 LazilyNovel 测试版",
                "summary": "首页数据看板已上线，码字编辑器即将开放。",
                "date": "2026-05-19",
                "tag": "公告",
            },
            {
                "id": 2,
                "title": "AI 工具集持续打磨中",
                "summary": "续写 / 灵感 / 审稿 / 漫画工坊 正在串成一条龙。",
                "date": "2026-05-15",
                "tag": "更新",
            },
        ],
        "tips": [
            {"id": 1, "title": "用对话开篇，AI 会接得更顺", "date": "2026-05-12"},
            {"id": 2, "title": "每章先列分镜，再补正文，效率翻倍", "date": "2026-05-08"},
        ],
        "changelog": [
            {"id": 1, "title": "v0.3 · 首页改版,加入数据看板", "date": "2026-05-19"},
            {"id": 2, "title": "v0.2 · 漫画工坊接入 Image2 高清模式", "date": "2026-05-10"},
        ],
    }


# ─── 图谱诊断 ────────────────────────────────────

@dataclass
class CheckResult:
    name: str
    ok: bool
    detail: str = ""
    latency_ms: float = 0.0


@dataclass
class DiagnosticsResult:
    text_llm: CheckResult = field(default_factory=lambda: CheckResult(name="文本LLM", ok=False))
    embedding: CheckResult = field(default_factory=lambda: CheckResult(name="Embedding", ok=False))
    neo4j: CheckResult = field(default_factory=lambda: CheckResult(name="Neo4j图数据库", ok=False))
    mini_extraction: CheckResult = field(default_factory=lambda: CheckResult(name="实体提取测试", ok=False))
    overall_ok: bool = False

    def to_dict(self):
        return {
            "checks": [asdict(self.text_llm), asdict(self.embedding), asdict(self.neo4j), asdict(self.mini_extraction)],
            "overall_ok": self.overall_ok,
        }


SAMPLE_TEXT = """秦朝从面试公司里出来，一脸沮丧。他母亲难产去世，父亲在他五岁时离奇失踪。
他靠着爷爷捡垃圾的微薄收入长大。回到家，房东张大爷骂道："再不交房租，把你的铺盖卷丢出去！" """


@router.post("/diagnostics", response_model=dict)
async def run_diagnostics(user: User = Depends(get_current_user)):
    """运行知识图谱全链路诊断：文本LLM → Embedding → Neo4j → 实体提取。"""
    result = DiagnosticsResult()

    # 1. 文本 LLM 连通性
    t0 = time.monotonic()
    result.text_llm = await _check_text_llm()
    result.text_llm.latency_ms = round((time.monotonic() - t0) * 1000)

    # 2. Embedding 连通性
    t0 = time.monotonic()
    result.embedding = await _check_embedding()
    result.embedding.latency_ms = round((time.monotonic() - t0) * 1000)

    # 3. Neo4j 连通性
    t0 = time.monotonic()
    result.neo4j = await _check_neo4j()
    result.neo4j.latency_ms = round((time.monotonic() - t0) * 1000)

    # 4. 迷你提取测试（仅当前三步都通过时执行）
    if result.text_llm.ok and result.embedding.ok and result.neo4j.ok:
        t0 = time.monotonic()
        result.mini_extraction = await _check_extraction()
        result.mini_extraction.latency_ms = round((time.monotonic() - t0) * 1000)
    else:
        result.mini_extraction = CheckResult(
            name="实体提取测试", ok=False,
            detail="前置检查未通过，跳过提取测试",
        )

    result.overall_ok = all([
        result.text_llm.ok, result.embedding.ok,
        result.neo4j.ok, result.mini_extraction.ok,
    ])
    return result.to_dict()


async def _check_text_llm() -> CheckResult:
    """用闲聊请求测试文本 LLM 连通性。"""
    from app.core.database import SessionLocal
    from app.models.llm_endpoint import LLMEndpoint, LLMEndpointKind
    from app.services import llm_endpoint_service

    db = SessionLocal()
    try:
        ep = db.query(LLMEndpoint).filter(
            LLMEndpoint.is_active == True,
            LLMEndpoint.kind == LLMEndpointKind.text,
        ).first()
        if not ep:
            return CheckResult(name="文本LLM", ok=False, detail="未找到激活的文本端点")
        api_key = llm_endpoint_service.decode_api_key(ep)
    finally:
        db.close()

    from openai import AsyncOpenAI
    from app.utils.retry import call_with_retry

    client = AsyncOpenAI(api_key=api_key, base_url=ep.base_url)
    try:
        resp = await call_with_retry(
            lambda: client.chat.completions.create(
                model=ep.model, messages=[{"role": "user", "content": "请回复一个词：测试成功"}], max_tokens=20,
            ),
            max_retries=1,
        )
        content = (resp.choices[0].message.content or "").strip()
        if content:
            return CheckResult(name="文本LLM", ok=True, detail=f"模型 {ep.model} 响应正常")
        return CheckResult(name="文本LLM", ok=False, detail=f"模型 {ep.model} 返回空内容")
    except Exception as e:
        return CheckResult(name="文本LLM", ok=False, detail=f"{type(e).__name__}: {e}")


async def _check_embedding() -> CheckResult:
    """测试 embedding 连通性：优先 UI 端点，其次 build_embedder_auto。"""
    from app.core.database import SessionLocal
    from app.models.llm_endpoint import LLMEndpoint, LLMEndpointKind
    from app.services import llm_endpoint_service, embedding_service

    db = SessionLocal()
    try:
        emb_ep = db.query(LLMEndpoint).filter(
            LLMEndpoint.is_active == True,
            LLMEndpoint.kind == LLMEndpointKind.embedding,
        ).first()
        if emb_ep:
            api_key = llm_endpoint_service.decode_api_key(emb_ep)
            embedder = embedding_service.build_embedder_from_endpoint(
                base_url=emb_ep.base_url, api_key=api_key, model=emb_ep.model,
            )
        else:
            embedder = embedding_service.build_embedder_auto()
    finally:
        db.close()

    if embedder is None:
        return CheckResult(name="Embedding", ok=False, detail="无法创建 embedding 实例")

    try:
        vec = await embedder.create(["ping"])
        # OllamaEmbedder 返回 list[float]；其他返回 list[list[float]]
        dim = len(vec[0]) if vec and isinstance(vec[0], list) else (len(vec) if vec else 0)
        return CheckResult(name="Embedding", ok=dim > 0, detail=f"向量维度 {dim}")
    except Exception as e:
        return CheckResult(name="Embedding", ok=False, detail=f"{type(e).__name__}: {e}")


async def _check_neo4j() -> CheckResult:
    """测试 Neo4j 连通性。"""
    from neo4j import GraphDatabase
    from app.core.config import settings

    try:
        driver = GraphDatabase.driver(settings.neo4j_uri, auth=(settings.neo4j_user, settings.neo4j_password))
        with driver.session() as session:
            result = session.run("RETURN 1 AS n")
            record = result.single()
            if record and record["n"] == 1:
                return CheckResult(name="Neo4j图数据库", ok=True, detail="连接正常")
            return CheckResult(name="Neo4j图数据库", ok=False, detail="查询返回异常")
    except Exception as e:
        return CheckResult(name="Neo4j图数据库", ok=False, detail=f"{type(e).__name__}: {e}")


async def _check_extraction() -> CheckResult:
    """用示例文本做一次完整的实体提取，验证 Graphiti 全链路。"""
    import uuid
    from datetime import datetime, timezone

    from graphiti_core.nodes import EpisodeType

    from app.services.novel_graph_service import (
        NOVEL_EDGE_TYPE_MAP,
        NOVEL_EDGE_TYPES,
        NOVEL_ENTITY_TYPES,
        NOVEL_EXTRACTION_INSTRUCTIONS,
        get_graphiti,
    )

    graphiti = await get_graphiti()
    if graphiti is None:
        return CheckResult(name="实体提取测试", ok=False, detail="Graphiti 未初始化")

    try:
        result = await graphiti.add_episode(
            name=f"诊断测试-{uuid.uuid4().hex[:6]}",
            episode_body=SAMPLE_TEXT,
            source_description="系统诊断自动测试",
            reference_time=datetime.now(timezone.utc),
            source=EpisodeType.text,
            group_id="diagnostics-test",
            entity_types=NOVEL_ENTITY_TYPES,
            edge_types=NOVEL_EDGE_TYPES,
            edge_type_map=NOVEL_EDGE_TYPE_MAP,
            custom_extraction_instructions=NOVEL_EXTRACTION_INSTRUCTIONS,
            previous_episode_uuids=None,
        )
        n_nodes = len(result.nodes) if result.nodes else 0
        n_edges = len(result.edges) if result.edges else 0
        if n_nodes == 0 and n_edges == 0:
            # 可能是文本 LLM 不支持结构化输出
            return CheckResult(
                name="实体提取测试", ok=False,
                detail="提取到 0 个实体 & 0 条关系，文本 LLM 可能不支持 json_schema 结构化输出",
            )
        nodes_preview = ", ".join(n.name for n in (result.nodes or [])[:5])
        return CheckResult(
            name="实体提取测试", ok=True,
            detail=f"提取 {n_nodes} 实体, {n_edges} 关系: {nodes_preview}",
        )
    except Exception as e:
        return CheckResult(name="实体提取测试", ok=False, detail=f"{type(e).__name__}: {e}")
