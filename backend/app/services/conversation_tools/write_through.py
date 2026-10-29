"""明确「写到第 N 章」指令的顺序执行器；每章独立落库，可安全续跑。

续跑语义（2026-10 补强）：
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
from app.services.blueprint_service import get_story_blueprint
from app.services.chapter_contract import _chapter_node
from app.services.conversation_tools.deps import _ConvDeps
from app.services.conversation_tools.textutils import _leaf_texts, _split_chapter_node
from app.services.conversation_tools.writing import write_chapter
from app.services.conversation_tools.writing._guard import _author_request_text, _author_write_intent, _is_blank_chapter
from app.services.novel_split_service import _cn_to_int
from app.services.outline_service import parse_outline
from shared.models.chapter import Chapter
from shared.models.story import Story


_THROUGH_COMMAND = re.compile(
    r"(?:写|生成|创作|连写|续写)(?:完|正文|章节)?(?:一直|一路|连续|直接)?"
    r"(?:到|至)第([零一二三四五六七八九十百千\d]+)[章节集]"
)
MAX_BATCH_WRITES = 10
# 首次 + 1 次重试：传输层已处理 5xx/429/断流，这里兜业务级瞬时失败。
MAX_CHAPTER_ATTEMPTS = 2


def parse_write_through_target(message: str) -> int | None:
    """只识别明确的正式写作命令，不把询问能力或否定句变成落库操作。"""
    draft, _, _ = _author_write_intent(message)
    if not draft:
        return None
    message = _author_request_text(message)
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
        if chapter is not None and not _is_blank_chapter(chapter.novel_content):
            return "written"
        leaves = _leaf_texts(parse_outline(story.plots))
        outline_summary = (
            _split_chapter_node(leaves[chapter_number - 1])[1]
            if len(leaves) >= chapter_number else ""
        )
        blueprint = get_story_blueprint(db, story_id) or {}
        chapter_story = str(_chapter_node(blueprint, chapter_number).get("story") or "").strip()
        return "planned" if outline_summary or chapter_story else "unplanned"


async def stream_write_through(
    deps: _ConvDeps,
    target: int,
) -> AsyncIterator[dict]:
    """产生与 agent 相同的工具事件，供现有 SSE/持久化轮次统一消费。"""
    deps.turn_write_limit = MAX_BATCH_WRITES
    written: list[int] = []
    skipped: list[int] = []
    review_needed: list[int] = []
    failed_chapter: int | None = None
    unplanned_chapter: int | None = None
    final_goal_unverified = False
    # 写章工具及各模式只读取 ctx.deps；不启动额外 agent 决策轮次。
    ctx = cast(RunContext[_ConvDeps], SimpleNamespace(deps=deps))

    # 先扫一遍再开写：进度能显示 i/N，也能提前定位章纲缺口，
    # 不会写到一半才发现第 K 章没规划。
    plan: list[int] = []
    for chapter_number in range(1, target + 1):
        state = await asyncio.to_thread(_chapter_state, deps.story_id, chapter_number)
        if state == "written":
            skipped.append(chapter_number)
            continue
        if state != "planned":
            unplanned_chapter = chapter_number
            break
        plan.append(chapter_number)
        if len(plan) >= MAX_BATCH_WRITES:
            break

    total = len(plan)
    for index, chapter_number in enumerate(plan, 1):
        yield {
            "type": "tool_start",
            "name": "write_chapter",
            "args": f'{{"chapter_number": {chapter_number}}}',
            "message": f"正在撰写第 {index}/{total} 章（全书第 {chapter_number} 章）…",
        }
        result = ""
        last_error: Exception | None = None
        for attempt in range(1, MAX_CHAPTER_ATTEMPTS + 1):
            try:
                result = await write_chapter(ctx, chapter_number)
                saved = await asyncio.to_thread(_chapter_state, deps.story_id, chapter_number)
                if saved != "written":
                    raise RuntimeError(result or "写作工具没有落库正文")
                last_error = None
                break
            except Exception as exc:  # noqa: BLE001 单章失败不拖垮整批，但也不跳过
                last_error = exc
                if attempt < MAX_CHAPTER_ATTEMPTS:
                    yield {"type": "delta", "text": f"第{chapter_number}章写入失败，正在重试一次…"}

        if last_error is not None:
            # 下一章依赖上一章正文，跳过去写会让连续性断裂 —— 停在失败章，
            # 但不再抛 error：前面已写的章节是有效成果，重发指令即可续跑。
            failed_chapter = chapter_number
            reason = (
                f"第{chapter_number}章写入失败（已重试 {MAX_CHAPTER_ATTEMPTS - 1} 次）：{last_error}"
            )
            yield {"type": "tool_result", "name": "write_chapter", "failed": True, "content": reason}
            break

        written.append(chapter_number)
        if any(mark in result for mark in (
            "交付清单硬性未达标", "语义检查确认", "语义检查失败", "终章目标未证实",
        )):
            review_needed.append(chapter_number)
        if "终章目标未证实" in result:
            final_goal_unverified = True
        yield {"type": "tool_result", "name": "write_chapter", "failed": False, "content": result}

    last = written[-1] if written else (skipped[-1] if skipped else 0)
    reached_target = last >= target and failed_chapter is None and unplanned_chapter is None

    parts: list[str] = []
    if written:
        span = f"第{written[0]}章" if len(written) == 1 else f"第{written[0]}–{written[-1]}章"
        parts.append(f"本轮新写 {len(written)} 章（{span}）")
    elif plan:
        parts.append("本轮没有新写章节")
    if skipped:
        parts.append(f"跳过已有正文 {len(skipped)} 章")

    if failed_chapter is not None:
        parts.append(
            f"第{failed_chapter}章写入失败，已停在上一章；"
            f"修复后发送「写到第{target}章」会从第{failed_chapter}章继续"
        )
    elif unplanned_chapter is not None:
        parts.append(
            f"第{unplanned_chapter}章没有可执行章纲，已停在此处；补齐大纲或蓝图后发送同一指令继续"
        )
    elif reached_target:
        parts.append(f"正文已保存到第{last}章")
    else:
        parts.append(
            f"单轮上限 {MAX_BATCH_WRITES} 章；再次发送同一指令会从第{last + 1}章继续"
        )

    if review_needed:
        parts.append(f"第{'、'.join(str(number) for number in review_needed)}章有未达标或待核项")
    if final_goal_unverified:
        parts.append("终章目标未证实，不能视为故事闭环")
    elif reached_target:
        parts.append("故事闭环仍需按最终正文核对")

    yield {"type": "delta", "text": "；".join(parts) + "。"}
