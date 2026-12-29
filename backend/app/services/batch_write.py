"""后台多章连写任务：由 TaskManager 驱动并支持随时停止与刷新恢复。"""
from __future__ import annotations

import asyncio
import json
import time
from typing import Any

from app.core.background import spawn
from app.core.logging import get_logger
from app.services.conversation_tools.deps import _ConvDeps
from app.services.conversation_tools.write_through import (
    _chapter_state_map,
    _story_unit,
    stream_write_through,
)
from app.services.task_manager import TaskManager, TaskStatus

logger = get_logger("services.batch_write")

MAX_BATCH_WRITE_CHAPTERS = 5
_WAIT_PLANNING_TIMEOUT_SECONDS = 180


def _parse_chapter_number(raw_args: str | None) -> int | None:
    if not raw_args:
        return None
    try:
        parsed = json.loads(raw_args)
    except Exception:  # noqa: BLE001 非 JSON 忽略
        return None
    val = parsed.get("chapter_number") if isinstance(parsed, dict) else None
    try:
        num = int(val)
        return num if num > 0 else None
    except (TypeError, ValueError):
        return None


async def _wait_for_planning(
    tm,
    task_id: str,
    wait_task_id: str,
    count: int,
) -> bool:
    """等待全书细纲与人物规划落地后再开写第 1 章；返回 False 表示连写任务已取消。"""
    last_msg = ""
    for _ in range(_WAIT_PLANNING_TIMEOUT_SECONDS):
        own = tm.get_task(task_id)
        if own is None or own.status == TaskStatus.FAILED:
            return False
        wt = tm.get_task(wait_task_id)
        if wt is None or wt.status in (TaskStatus.COMPLETED, TaskStatus.FAILED):
            return True
        pct = max(0, min(100, int(wt.progress or 0)))
        target_label = "第 1 章" if count == 1 else f"前 {count} 章"
        msg = f"角色档案后台收尾中，完成后自动{'开写' if count == 1 else '连写'}{target_label}"
        if msg != last_msg:
            tm.update_task(
                task_id,
                progress=min(12, 3 + pct // 10),
                message=msg,
                progress_detail={
                    "written_chapters": [],
                    "target_count": count,
                    "current_chapter": None,
                    "waiting_planning": True,
                },
            )
            last_msg = msg
        await asyncio.sleep(1.0)
    return True


async def _run_batch_write(
    task_id: str,
    story_id: int,
    user_id: int | str,
    title: str,
    count: int,
    cfg: Any,
    cfg_map: dict | None,
    wait_task_id: str | None,
) -> None:
    tm = TaskManager()

    def _is_cancelled() -> bool:
        task = tm.get_task(task_id)
        return task is None or task.status == TaskStatus.FAILED

    try:
        if wait_task_id:
            should_continue = await _wait_for_planning(tm, task_id, wait_task_id, count)
            if not should_continue or _is_cancelled():
                return

        unit = _story_unit(story_id)
        written: list[int] = []
        current_chapter: int | None = None
        last_error: str | None = None
        last_delta: str = ""
        last_progress_ts = 0.0
        last_progress_msg = ""

        def _progress_pct() -> int:
            return min(95, 15 + int(80 * len(written) / max(1, count)))

        def _detail(cur: int | None) -> dict[str, Any]:
            return {
                "written_chapters": list(written),
                "target_count": count,
                "current_chapter": cur,
                "unit": unit,
                "waiting_planning": False,
            }

        def _on_sub_progress(sub_msg: str) -> None:
            nonlocal last_progress_ts, last_progress_msg
            text = (sub_msg or "").strip()
            if not text or _is_cancelled():
                return
            now = time.monotonic()
            if text == last_progress_msg or (now - last_progress_ts < 0.8):
                return
            last_progress_ts = now
            last_progress_msg = text
            tm.update_task(
                task_id,
                progress=min(95, _progress_pct() + (4 if current_chapter else 0)),
                message=text[:120],
                progress_detail=_detail(current_chapter),
            )

        prompt = f"写到第{count}{unit}"
        dep_user_id: Any = int(user_id) if str(user_id).isdigit() else user_id
        deps = _ConvDeps(
            story_id=story_id,
            user_id=dep_user_id,
            cfg=cfg,
            cfg_map=cfg_map,
            user_message=prompt,
            wait_for_fact_sync=False,
            resume_fact_catchup=True,
            progress=_on_sub_progress,
        )
        # 后台连写使用快速直出管线（关思考 + 字数不足兜底），避免整章思考导致数分钟慢写
        deps.fast_auto_write = True  # type: ignore[attr-defined]

        async for event in stream_write_through(deps, count):
            if _is_cancelled():
                return
            etype = event.get("type")
            if etype == "tool_start" and event.get("name") == "write_chapter":
                parsed_ch = _parse_chapter_number(event.get("args"))
                if parsed_ch is not None:
                    current_chapter = parsed_ch
                tm.update_task(
                    task_id,
                    progress=_progress_pct(),
                    message=(
                        f"正在撰写第 {current_chapter}/{count} {unit}…（《{title}》）"
                        if current_chapter
                        else f"正在撰写第 {len(written) + 1}/{count} {unit}…"
                    ),
                    progress_detail=_detail(current_chapter),
                )
            elif etype == "tool_result" and event.get("name") == "write_chapter":
                if event.get("failed"):
                    last_error = str(
                        event.get("content") or f"第{current_chapter or ''}{unit}写入失败"
                    )[:300]
                elif current_chapter is not None:
                    if current_chapter not in written:
                        written.append(current_chapter)
                        written.sort()
                    done_n = len(written)
                    tm.update_task(
                        task_id,
                        progress=_progress_pct(),
                        message=(
                            f"已完成前 {done_n}/{count} {unit}，准备收尾…"
                            if done_n >= count
                            else f"已完成第 {current_chapter} {unit}（{done_n}/{count}），继续下一{unit}…"
                        ),
                        progress_detail=_detail(current_chapter),
                    )
            elif etype == "delta":
                text = str(event.get("text") or "").strip()
                if text:
                    last_delta = text

        if _is_cancelled():
            return

        states = _chapter_state_map(story_id, count)
        final_written = [n for n in range(1, count + 1) if states.get(n) == "written"]
        if not final_written and written:
            final_written = sorted(set(written))

        final_detail = {
            "written_chapters": final_written,
            "target_count": count,
            "current_chapter": None,
            "unit": unit,
            "waiting_planning": False,
        }

        draft = next((n for n, state in states.items() if state == "draft"), None)
        if draft is not None and not last_error:
            from app.services.chapter_status import draft_notice

            last_error = draft_notice(draft)
        if not last_error and "事实同步尚未完成" in last_delta:
            last_error = last_delta[:300]
        if last_error and len(final_written) < count:
            tm.update_task(
                task_id,
                progress_detail=final_detail,
                message=last_error,
            )
            tm.fail_task(task_id, last_error)
            return

        if not final_written:
            err = last_delta[:300] if last_delta else "未能生成任何章节正文，请检查章节大纲或模型配置"
            tm.update_task(task_id, progress_detail=final_detail, message=err)
            tm.fail_task(task_id, err)
            return

        done_msg = (
            f"已完成前 {len(final_written)} {unit}正文（《{title}》）"
            if len(final_written) >= count
            else f"已生成 {len(final_written)} {unit}正文（其余章节缺少可执行章纲）"
        )
        tm.update_task(
            task_id,
            progress=100,
            message=done_msg,
            progress_detail=final_detail,
        )
        tm.complete_task(
            task_id,
            result={
                "story_id": story_id,
                "written_chapters": final_written,
                "target_count": count,
                "unit": unit,
            },
        )
    except asyncio.CancelledError:
        tm.cancel_task(task_id, reason="用户已停止连写")
    except Exception as exc:  # noqa: BLE001 后台任务异常收敛到任务态
        logger.exception("后台连写任务 %s 失败 (story_id=%s)", task_id, story_id)
        tm.fail_task(task_id, str(exc)[:300])


def spawn_batch_write_chapters(
    *,
    story_id: int,
    user_id: int | str,
    title: str,
    count: int,
    cfg: Any,
    cfg_map: dict | None = None,
    wait_task_id: str | None = None,
) -> str | None:
    """派生后台多章连写任务；同书已有活跃任务时直接复用其 task_id。"""
    target = max(0, min(MAX_BATCH_WRITE_CHAPTERS, int(count or 0)))
    if target <= 0 or cfg is None:
        return None

    task_user_id = str(user_id)
    tm = TaskManager()
    metadata = {
        "story_id": story_id,
        "title": title,
        "target_count": target,
        "wait_task_id": wait_task_id,
    }
    task_id = tm.create_task_if_not_running(
        "batch_write",
        story_id=story_id,
        metadata=metadata,
        user_id=task_user_id,
    )
    if task_id is None:
        for existing in tm.list_tasks("batch_write", limit=20, user_id=task_user_id):
            if (existing.metadata or {}).get("story_id") == story_id and existing.status in (
                TaskStatus.PENDING,
                TaskStatus.PROCESSING,
            ):
                return existing.task_id
        return None

    tm.update_task(
        task_id,
        status=TaskStatus.PROCESSING,
        progress=3,
        message=f"准备连写前 {target} 章（《{title}》）…",
        progress_detail={
            "written_chapters": [],
            "target_count": target,
            "current_chapter": None,
            "waiting_planning": bool(wait_task_id),
        },
    )
    spawn(
        _run_batch_write(
            task_id=task_id,
            story_id=story_id,
            user_id=user_id,
            title=title,
            count=target,
            cfg=cfg,
            cfg_map=cfg_map,
            wait_task_id=wait_task_id,
        ),
        name=f"batch_write_{task_id}",
    )
    return task_id
