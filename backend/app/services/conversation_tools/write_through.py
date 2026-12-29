"""明确「写到第 N 章 / 再写 N 章」指令的顺序执行器；每章独立落库，可安全续跑。

续跑语义（2026-10 补强）：
- 「写10章」按当前已写进度再推进10章，单轮最多 10 章；
- 每章独立落库，已写章节永远跳过；
- 单章失败重试一次，仍失败就停在原地，**不丢前面已写的章节**；
- 停在失败章 / 章纲缺口时不再抛 `error`，而是给一段可执行的续跑指引；
- 重发同一指令即从断点继续（「写到第 N 章」是幂等的）。
"""
from __future__ import annotations

import asyncio
import re
from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import cast

from pydantic_ai import RunContext

from app.core.database import SessionLocal
from app.exceptions import BadRequest, ChapterContentLocked, Conflict
from app.services.blueprint_service import get_story_blueprint
from app.services.chapter_status import chapter_statuses, draft_notice, first_unfinished
from app.services.chapter_contract import _chapter_node
from app.services.conversation_tools.deps import _ConvDeps
from app.services.conversation_tools.textutils import _leaf_texts, _split_chapter_node
from app.services.conversation_tools.writing import write_chapter
from app.services.conversation_tools.writing._guard import _author_request_text, _author_write_intent
from app.services.novel_split_service import _cn_to_int
from app.services.outline_service import parse_outline
from shared.models.chapter import Chapter
from shared.models.story import Story


_THROUGH_COMMAND = re.compile(
    r"(?:写|生成|创作|连写|续写)(?:完|正文|章节)?(?:一直|一路|连续|直接)?"
    r"(?:到|至)第([零一二三四五六七八九十百千\d]+)[章节集]"
)
_COUNT_COMMAND = re.compile(
    r"(?:写|生成|创作|连写|续写)(?:完|正文|章节)?\s*"
    r"([零一二三四五六七八九十百千\d]+)\s*[章节集]"
)
MAX_BATCH_WRITES = 10
# 首次 + 1 次重试：传输层已处理 5xx/429/断流，这里兜业务级瞬时失败。
MAX_CHAPTER_ATTEMPTS = 2

_ANALYSIS_ONLY = re.compile(
    r"(?:请|帮我|给我|一起)?(?:分析|讨论|评估|解释|比较|预测)"
    r"|(?:会怎样|会如何|的效果|方案(?:是否|可行|怎么样|如何)|可行性"
    r")"
)


def _analysis_request(message: str) -> bool:
    """讨论/预测句不能因为里面出现“写10章”就真的批量落库。"""
    return bool(_ANALYSIS_ONLY.search(_author_request_text(message)))


def parse_write_through_target(message: str) -> int | None:
    """只识别明确的正式写作命令，不把询问能力或否定句变成落库操作。"""
    draft, _, _ = _author_write_intent(message)
    if not draft:
        return None
    message = _author_request_text(message)
    if _analysis_request(message):
        return None
    match = _THROUGH_COMMAND.search(message)
    if match is None:
        return None
    prefix = message[:match.start()]
    if any(word in prefix for word in (
        "能不能", "能否", "是否", "假如", "如果", "为什么", "怎么", "会不会",
        "我想知道", "请解释", "举例", "假设",
    )) or re.search(r"[吗么]\s*[？?]?\s*$", message):
        return None
    if re.search(r"(?:不要|别|禁止|无需|不需要)[^，。；;\n]{0,4}$", prefix):
        return None
    if re.search(r"(?:把|将|给)(?:这个|本书的)?(?:蓝图|大纲|章纲|规划)[^，。；;\n]{0,4}$", prefix):
        return None
    target = _cn_to_int(match.group(1))
    return target if target is not None and 1 <= target <= 1000 else None


def parse_write_through_count(message: str) -> int | None:
    """识别「写10章 / 连写十章」这类相对数量，不把「写第10章」当成数量。"""
    draft, _, _ = _author_write_intent(message)
    if not draft:
        return None
    text = _author_request_text(message)
    if _analysis_request(text):
        return None
    match = _COUNT_COMMAND.search(text)
    if match is None:
        return None
    prefix = text[:match.start()]
    if any(word in prefix for word in (
        "能不能", "能否", "是否", "假如", "如果", "为什么", "怎么", "会不会",
        "我想知道", "请解释", "举例", "假设",
    )) or re.search(r"[吗么]\s*[？?]?\s*$", text):
        return None
    if re.search(r"(?:不要|别|禁止|无需|不需要)[^，。；;\n]{0,6}$", prefix):
        return None
    count = _cn_to_int(match.group(1))
    return count if count is not None and 1 <= count <= MAX_BATCH_WRITES else None


def _chapter_state(story_id: int, chapter_number: int) -> str:
    """每章写前重读库：written / planned / unplanned，不信任上轮缓存。"""
    with SessionLocal() as db:
        story = db.get(Story, story_id)
        if story is None:
            return "unplanned"
        chapter = (
            db.query(Chapter)
            .filter(Chapter.story_id == story_id, Chapter.chapter_number == chapter_number)
            .first()
        )
        if chapter is not None:
            state = chapter_statuses(db, [chapter])[chapter_number]
            if state != "empty":
                return state
        leaves = _leaf_texts(parse_outline(story.plots))
        outline_summary = (
            _split_chapter_node(leaves[chapter_number - 1])[1]
            if len(leaves) >= chapter_number else ""
        )
        blueprint = get_story_blueprint(db, story_id) or {}
        node = _chapter_node(blueprint, chapter_number)
        chapter_story = str(node.get("story") or node.get("summary") or "").strip()
        if (story.length_type or "") == "script":
            from app.services.script_writer import load_script_outline

            script_outline = load_script_outline(db, story_id)
            if not script_outline or script_outline.get("pending"):
                return "unplanned"
            episodes = script_outline.get("episodes") or []
            return "planned" if 1 <= chapter_number <= len(episodes) else "unplanned"
        return "planned" if outline_summary or chapter_story else "unplanned"


def _chapter_state_map(story_id: int, max_chapter: int) -> dict[int, str]:
    """批量扫描只加载一次故事/蓝图/章节状态，避免千章逐章查库。"""
    limit = max(1, min(int(max_chapter), 1000))
    with SessionLocal() as db:
        story = db.get(Story, story_id)
        if story is None:
            return {number: "unplanned" for number in range(1, limit + 1)}
        rows = db.query(Chapter.id, Chapter.chapter_number, Chapter.novel_content, Chapter.content_version).filter(
            Chapter.story_id == story_id, Chapter.chapter_number <= limit,
        ).all()
        statuses = chapter_statuses(db, rows)
        if (story.length_type or "") == "script":
            from app.services.script_writer import load_script_outline

            outline = load_script_outline(db, story_id)
            planned = (
                set(range(1, len(outline.get("episodes") or []) + 1))
                if outline and not outline.get("pending") else set()
            )
        else:
            planned: set[int] = set()
            for index, leaf in enumerate(_leaf_texts(parse_outline(story.plots)), 1):
                _, summary = _split_chapter_node(leaf)
                if summary:
                    planned.add(index)
            blueprint = get_story_blueprint(db, story_id) or {}
            from app.services.blueprint_service._schema import _contract_chapters

            length_type = story.length_type or "long"
            for act in blueprint.get("acts") or []:
                if not isinstance(act, dict):
                    continue
                for node in _contract_chapters(act, length_type):
                    number = node.get("number") if isinstance(node, dict) else None
                    if isinstance(number, int) and str(node.get("story") or node.get("summary") or "").strip():
                        planned.add(number)
    states: dict[int, str] = {}
    for number in range(1, limit + 1):
        if statuses.get(number) in ("draft", "written"):
            states[number] = statuses[number]
        elif number in planned:
            states[number] = "planned"
        else:
            states[number] = "unplanned"
    return states


def _story_unit(story_id: int) -> str:
    with SessionLocal() as db:
        story = db.get(Story, story_id)
    return "集" if story is not None and story.length_type == "script" else "章"


def _batch_progress_summary(
    story_id: int,
    chapter_numbers: list[int],
    *,
    next_chapter: int,
    unit: str,
) -> str:
    with SessionLocal() as db:
        rows = (
            db.query(Chapter)
            .filter(
                Chapter.story_id == story_id,
                Chapter.chapter_number.in_(chapter_numbers),
            )
            .order_by(Chapter.chapter_number)
            .all()
        )
    titles = {row.chapter_number: row.title or f"第{row.chapter_number}{unit}" for row in rows}
    completed = "、".join(
        f"第{number}{unit}《{titles.get(number, '')}》" for number in chapter_numbers
    )
    return (
        f"每 5 {unit}批量写作检查点（已完成 {completed}）："
        f"每{unit}正文后的事实同步已在继续前确认完成；下一{unit}从第{next_chapter}{unit}开始，紧接已校验事实推进。"
        "人物位置、伤势、资源、已知信息与伏笔状态以同步后的章节事实和正文为准。"
    )


async def stream_write_through(
    deps: _ConvDeps,
    target: int | None,
    *,
    count: int | None = None,
) -> AsyncIterator[dict]:
    """产生与 agent 相同的工具事件，供现有 SSE/持久化轮次统一消费。"""
    deps.turn_write_limit = MAX_BATCH_WRITES
    if deps.turn_id is not None:
        deps.wait_for_fact_sync = True
    unit = await asyncio.to_thread(_story_unit, deps.story_id)
    with SessionLocal() as db:
        rows = (
            db.query(Chapter)
            .filter(Chapter.story_id == deps.story_id)
            .order_by(Chapter.chapter_number)
            .all()
        )
        statuses = chapter_statuses(db, rows)
    last_written = first_unfinished(statuses) - 1
    if statuses.get(last_written + 1) == "draft" and (target is None or target > last_written):
        yield {"type": "delta", "text": draft_notice(last_written + 1)}
        return
    checkpoint_enabled = bool(
        deps.wait_for_fact_sync and deps.auto_sync and deps.turn_id is not None
    )
    catchup_enabled = bool(
        deps.auto_sync and (
            checkpoint_enabled or getattr(deps, "resume_fact_catchup", False)
        )
    )
    sync_every = max(1, int(getattr(deps, "fact_sync_every", 5) or 5))
    if catchup_enabled and last_written > 0:
        from app.services.memory_facts import (
            auto_fact_sync_enabled,
            sync_chapter_range_facts,
        )

        if auto_fact_sync_enabled(deps.story_id, auto_sync=deps.auto_sync):
            ready, detail = await sync_chapter_range_facts(
                deps.story_id, 1, last_written,
            )
            if not ready:
                yield {
                    "type": "delta",
                    "text": (
                        f"第{last_written}{unit}正文已存在，但事实同步尚未完成"
                        f"（{detail}）；为避免续章记忆漂移，本批未继续。"
                    ),
                }
                return
    if count is not None:
        target = min(last_written + count, 1000)
    elif target is None:
        raise ValueError("缺少目标章节号或连写章数")
    written: list[int] = []
    skipped: list[int] = []
    review_needed: list[int] = []
    failed_chapter: int | None = None
    unplanned_chapter: int | None = None
    sync_blocked_chapter: int | None = None
    final_goal_unverified = False
    # 写章工具及各模式只读取 ctx.deps；不启动额外 agent 决策轮次。
    ctx = cast(RunContext[_ConvDeps], SimpleNamespace(deps=deps))

    # 先扫一遍再开写：进度能显示 i/N，也能提前定位章纲缺口，
    # 不会写到一半才发现第 K 章没规划。
    blocked_draft = None
    plan: list[int] = []
    initial_states = await asyncio.to_thread(
        _chapter_state_map, deps.story_id, target,
    )
    for chapter_number in range(1, target + 1):
        state = initial_states.get(chapter_number, "unplanned")
        if state == "written":
            skipped.append(chapter_number)
            continue
        if state == "draft":
            blocked_draft = chapter_number
            break
        if state != "planned":
            unplanned_chapter = chapter_number
            break
        plan.append(chapter_number)
        if len(plan) >= MAX_BATCH_WRITES:
            break

    total = len(plan)
    # 多章连写（≥2 章）统一走快速直出管线（关思考 + 字数兜底），避免懒懒对话连写每章思考 2 分钟；
    # 单章精写（plan 只有 1 章）保持原有 planner/思考管线不变。
    if total >= 2:
        deps.fast_auto_write = True  # type: ignore[attr-defined]
    for index, chapter_number in enumerate(plan, 1):
        # 扫描后到真正落笔前可能已有别的任务写进这一章；再查一次，宁可少写也不覆盖。
        current_state = await asyncio.to_thread(_chapter_state, deps.story_id, chapter_number)
        if current_state == "written":
            skipped.append(chapter_number)
            continue
        if current_state == "draft":
            blocked_draft = chapter_number
            break
        if current_state != "planned":
            unplanned_chapter = chapter_number
            break
        yield {
            "type": "tool_start",
            "name": "write_chapter",
            "args": f'{{"chapter_number": {chapter_number}}}',
            "message": f"正在撰写第 {index}/{total} {unit}（全书第 {chapter_number} {unit}）…",
        }
        result = ""
        last_error: Exception | None = None
        for attempt in range(1, MAX_CHAPTER_ATTEMPTS + 1):
            try:
                deps.turn_committed_chapters.discard(chapter_number)
                result = await write_chapter(ctx, chapter_number)
                saved = await asyncio.to_thread(_chapter_state, deps.story_id, chapter_number)
                if saved != "written":
                    raise RuntimeError(result or "写作工具没有落库正文")
                if deps.turn_id is not None and chapter_number not in deps.turn_committed_chapters:
                    raise RuntimeError("章节已有正文，但不是本轮工具提交，不能算作本轮成果")
                last_error = None
                break
            except (BadRequest, Conflict, ChapterContentLocked) as exc:
                # 质量门、版本冲突和正文锁都是确定性失败；重试只会重复生成，不会自愈。
                last_error = exc
                break
            except Exception as exc:  # noqa: BLE001 单章失败不拖垮整批，但也不跳过
                last_error = exc
                if attempt < MAX_CHAPTER_ATTEMPTS:
                    yield {"type": "delta", "text": f"第{chapter_number}{unit}写入失败，正在重试一次…"}

        if last_error is not None:
            # 下一章依赖上一章正文，跳过去写会让连续性断裂 —— 停在失败章，
            # 但不再抛 error：前面已写的章节是有效成果，重发指令即可续跑。
            failed_chapter = chapter_number
            reason = (
                f"第{chapter_number}{unit}写入失败（已重试 {MAX_CHAPTER_ATTEMPTS - 1} 次）：{last_error}"
            )
            yield {"type": "tool_result", "name": "write_chapter", "failed": True, "content": reason}
            break

        written.append(chapter_number)
        if checkpoint_enabled and (
            sync_every == 1 or chapter_number % sync_every == 0
        ):
            from app.services.memory_facts import sync_chapter_range_facts

            yield {
                "type": "delta",
                "text": (
                    f"第{chapter_number}{unit}已落库，正在同步本章记忆事实…"
                    if sync_every == 1 else
                    f"第{chapter_number}{unit}已落库，正在批量同步最近 {sync_every} {unit}的事实检查点…"
                ),
            }
            start = (
                chapter_number
                if sync_every == 1 else max(1, chapter_number - sync_every + 1)
            )
            ready, detail = await sync_chapter_range_facts(
                deps.story_id,
                start,
                chapter_number,
            )
            if not ready:
                sync_blocked_chapter = chapter_number
                yield {
                    "type": "tool_result",
                    "name": "chapter_checkpoint",
                    "failed": True,
                    "content": (
                        f"第{chapter_number}{unit}正文已保存，但事实同步未完成：{detail}"
                    ),
                }
                break
            if len(written) % 5 == 0:
                try:
                    from .writing.tool_progress import update_progress

                    await update_progress(
                        ctx,
                        _batch_progress_summary(
                            deps.story_id,
                            written[-5:],
                            next_chapter=chapter_number + 1,
                            unit=unit,
                        ),
                    )
                    yield {
                        "type": "delta",
                        "text": f"已追加第{chapter_number - 4}–{chapter_number}{unit}创作检查点。",
                    }
                except Exception as exc:  # noqa: BLE001 账本失败不能回滚已写正文
                    yield {
                        "type": "delta",
                        "text": f"第{chapter_number}{unit}正文已保存，但创作检查点写入失败：{exc}",
                    }
        if any(mark in result for mark in (
            "交付清单硬性未达标", "语义检查确认", "语义检查失败", "终章目标未证实",
        )):
            review_needed.append(chapter_number)
        if "终章目标未证实" in result:
            final_goal_unverified = True
        yield {"type": "tool_result", "name": "write_chapter", "failed": False, "content": result}

    progress_numbers = [*written, *skipped]
    last = max(progress_numbers, default=0)
    reached_target = last >= target and failed_chapter is None and unplanned_chapter is None

    parts: list[str] = []
    if written:
        span = (
            f"第{written[0]}{unit}"
            if len(written) == 1 else f"第{written[0]}–{written[-1]}{unit}"
        )
        parts.append(f"本轮新写 {len(written)} {unit}（{span}）")
    elif plan:
        parts.append("本轮没有新写章节")
    if skipped:
        parts.append(f"跳过已有正文 {len(skipped)} {unit}")

    if failed_chapter is not None:
        parts.append(
            f"第{failed_chapter}{unit}写入失败，已停在上一{unit}；"
            f"修复后发送「写到第{target}{unit}」会从第{failed_chapter}{unit}继续"
            + (f"（原因：{last_error}）" if last_error is not None else "")
        )
    elif blocked_draft is not None:
        parts.append(draft_notice(blocked_draft))
    elif unplanned_chapter is not None:
        parts.append(
            f"第{unplanned_chapter}{unit}没有可执行章纲，已停在此处；补齐大纲或蓝图后发送同一指令继续"
        )
    elif sync_blocked_chapter is not None:
        parts.append(
            f"第{sync_blocked_chapter}{unit}已保存但事实同步未完成，已停止批量；"
            "同步完成后重发同一指令会从下一章继续"
        )
    elif reached_target:
        parts.append(f"正文已保存到第{last}{unit}")
    else:
        parts.append(
            f"单轮上限 {MAX_BATCH_WRITES} {unit}；再次发送同一指令会从第{last + 1}{unit}继续"
        )

    if review_needed:
        parts.append(f"第{'、'.join(str(number) for number in review_needed)}{unit}有未达标或待核项")
    message = str(getattr(deps, "user_message", "") or "")
    if written and any(word in message for word in ("检查", "检测", "核对", "验收")):
        parts.append("逐章已执行交付契约与机械自检，需修项按单章预算自动修订")
    if written and any(word in message for word in ("修改", "修订", "改稿", "重写", "修正")):
        parts.append("后置改稿已并入单章写作流水线；未过硬门的草稿不提交，也不重复整章重写")
    if final_goal_unverified:
        parts.append("终章目标未证实，不能视为故事闭环")
    elif reached_target:
        parts.append("故事闭环仍需按最终正文核对")

    yield {"type": "delta", "text": "；".join(parts) + "。"}
