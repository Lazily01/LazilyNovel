"""明确「写到第 N 章」指令的顺序执行器；每章独立落库，可安全续跑。"""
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
    final_goal_unverified = False
    # 写章工具及各模式只读取 ctx.deps；不启动额外 agent 决策轮次。
    ctx = cast(RunContext[_ConvDeps], SimpleNamespace(deps=deps))
    for chapter_number in range(1, target + 1):
        state = await asyncio.to_thread(_chapter_state, deps.story_id, chapter_number)
        if state == "written":
            skipped.append(chapter_number)
            continue
        if state != "planned":
            reason = f"第{chapter_number}章没有可执行章纲，已停在此处；请先补齐大纲或蓝图，再发送同一指令续写。"
            yield {"type": "delta", "text": reason}
            return
        if len(written) >= MAX_BATCH_WRITES:
            yield {
                "type": "delta",
                "text": f"本轮已按顺序写入 {len(written)} 章，到第{written[-1]}章；"
                "单轮上限 10 章。再次发送同一指令，会从第一章未完成的章节继续。",
            }
            return
        yield {
            "type": "tool_start", "name": "write_chapter",
            "args": f'{{"chapter_number": {chapter_number}}}',
        }
        try:
            result = await write_chapter(ctx, chapter_number)
            saved = await asyncio.to_thread(_chapter_state, deps.story_id, chapter_number)
            if saved != "written":
                raise RuntimeError(result or "写作工具没有落库正文")
        except Exception as exc:  # noqa: BLE001 保留前面已写章节，向任务层报告失败
            reason = f"第{chapter_number}章写入失败，前面已完成的章节保留。重试同一指令会跳过已写章节：{exc}"
            yield {"type": "tool_result", "name": "write_chapter", "failed": True, "content": reason}
            yield {"type": "delta", "text": reason}
            yield {"type": "error", "message": reason}
            return
        written.append(chapter_number)
        if any(mark in result for mark in (
            "交付清单硬性未达标", "语义检查确认", "语义检查失败", "终章目标未证实",
        )):
            review_needed.append(chapter_number)
        if "终章目标未证实" in result:
            final_goal_unverified = True
        yield {"type": "tool_result", "name": "write_chapter", "failed": False, "content": result}
    last = written[-1] if written else target
    yield {
        "type": "delta",
        "text": (
            f"正文已保存到第{last}章；本轮新写 {len(written)} 章，跳过已有正文 {len(skipped)} 章。"
            + (f"第{'、'.join(str(number) for number in review_needed)}章有未达标或待核项；" if review_needed else "")
            + ("终章目标未证实，不能视为故事闭环。" if final_goal_unverified else "故事闭环仍需按最终正文核对。")
        ),
    }
