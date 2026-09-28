"""创作进度账本：每5章追加一节，超限截旧保新。"""
from __future__ import annotations
from app.exceptions import AppError, BadRequest

from app.core.database import SessionLocal
from app.services.conversation_turns import fence_turn_write
from app.models.craft_doc import CraftDoc

from pydantic_ai import RunContext

from app.core.logging import get_logger

from ..cache import _invalidate_story_cache
from ..deps import _ConvDeps

logger = get_logger("services.conversation_tools.writing")

async def update_progress(
    ctx: RunContext[_ConvDeps],
    summary: str,
) -> str:
    """更新创作进度账本（长篇每5章后调用），追加写入创作材料 progress 文档。

    使用场景：每写完5章（第5、10、15…章），把这一组的进度追加进账本。
    账本是**追加生长**的（不是整体替换）：每次调用在文末追加一节，
    超过上限截掉最旧部分——对应 novel-writer 的连续性账本，长篇不崩的地基。
    summary 内容：已完成章数、最近剧情停点、人物状态（位置/伤势/资源/关系/
    已知信息）、能力状态（解锁/限制/代价）、伏笔账本（埋设/推进/回收）、
    续写入口（下一章标题/场景/必须承接的动作）。
    """
    summary = (summary or "").strip()
    if not summary:
        raise BadRequest("进度内容不能为空")
    try:

        entry = f"## 进度更新\n{summary[:2500]}"
        with SessionLocal() as db:
            fence_turn_write(db, ctx.deps.turn_id)
            row = (
                db.query(CraftDoc)
                .filter(
                    CraftDoc.story_id == ctx.deps.story_id,
                    CraftDoc.kind == "progress",
                )
                .first()
            )
            if row:
                merged = ((row.content or "") + "\n\n" + entry).strip()
                # 账本上限：超出截掉最旧（保留最新），尾部是续写入口
                row.content = merged[-8000:] if len(merged) > 8000 else merged
            else:
                db.add(CraftDoc(
                    user_id=ctx.deps.user_id or 1,
                    story_id=ctx.deps.story_id,
                    kind="progress",
                    title="创作进度账本",
                    content=entry,
                ))
            db.commit()
        _invalidate_story_cache(ctx.deps.story_id)
        return f"已追加创作进度（本次 {len(entry)} 字），后续章节将按最新入口续写。"
    except (RuntimeError, AppError):
        raise
    except Exception as exc:
        logger.warning("update_progress 失败: %s", exc)
        raise BadRequest("进度更新失败") from exc
