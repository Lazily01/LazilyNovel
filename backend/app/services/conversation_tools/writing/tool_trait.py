"""作者反馈固化：角色人设/说话习惯写入长期设定。"""
from __future__ import annotations

from pydantic_ai import RunContext

from app.exceptions import AppError
from app.core.logging import get_logger

from ..cache import _invalidate_story_cache
from ..deps import _ConvDeps

logger = get_logger("services.conversation_tools.writing")

async def update_character_trait(
    ctx: RunContext[_ConvDeps],
    character_name: str,
    trait_text: str,
) -> str:
    """把作者对角色的人设/说话习惯等反馈固化为长期设定（后续写章自动带上）。

    使用场景：作者说「这个角色说话太文绉绉了」「他不该这么冲动」时调用。
    写入 entity_override 层（override_type=author_trait），写作锚点注入时
    自动附在该角色的「作者设定」里，全程零 LLM 成本。
    character_name：角色名（需与作品内一致）。
    trait_text：作者对该角色的设定描述（如"说话文绉绉，爱引经据典"）。
    """
    try:
        from app.core.analysis_engine import ensure_analysis_engine_importable

        ensure_analysis_engine_importable()
        from src.db.entity_override_store import load_overrides, save_override

        name = character_name.strip()[:40]
        trait = trait_text.strip()[:300]
        if not name or not trait:
            raise RuntimeError("角色名与设定内容不能为空")

        novel_id = str(ctx.deps.story_id)
        existing = ""
        for o in await load_overrides(novel_id):
            if o.get("override_type") == "author_trait" and o.get("override_key") == name:
                existing = str((o.get("override_json") or {}).get("trait") or "").strip()
                break
        merged = (f"{existing}；{trait}" if existing else trait)[:500]
        await save_override(novel_id, "author_trait", name, {"trait": merged})
        _invalidate_story_cache(ctx.deps.story_id)
        return f"已记录作者设定：{name}——{trait[:80]}（后续写作会遵守）"
    except (RuntimeError, AppError):
        raise
    except Exception as exc:
        logger.warning("update_character_trait 失败: %s", exc)
        raise RuntimeError("作者设定固化失败") from exc

