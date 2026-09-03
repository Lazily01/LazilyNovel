"""故事级角色设定。

从 app/routers/stories.py（1068 行）按业务域拆分（拆上帝模块）。
对外 API 契约与路由声明顺序保持不变；router 实例在 _router.py。
"""


from fastapi import Depends
from sqlalchemy.orm import Session

from app.core.config import settings
from app.deps import get_db, get_owned_story
from shared.models.story import Story
from app.schemas.ai import CharacterProfilesFreeFormIn
from app.services import story_service

from app.routers.stories._router import logger, router  # noqa: F401  (router 供装饰器使用)



# ─── 故事级角色设定 ────────────────────────────────
@router.get("/{story_id}/characters")
def get_story_characters(story: Story = Depends(get_owned_story)):
    return {"characters": (story.character_profiles or "").strip()}


@router.put("/{story_id}/characters")
def save_story_characters(
    payload: CharacterProfilesFreeFormIn,
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
):
    body = payload.model_dump(exclude_none=True)
    text = story_service.parse_character_profile(
        body, max_chars=settings.max_character_profile_chars
    )
    story.character_profiles = text
    db.commit()
    return {"ok": True}
