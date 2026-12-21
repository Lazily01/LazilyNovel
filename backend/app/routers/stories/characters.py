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


def _sync_character_voices_to_blueprint(db: Session, story_id: int, raw_profiles: str) -> None:
    """将统一角色编辑器里的声线字段轻量镜像到蓝图 characters_state（仅当蓝图已存在且字段变化时写入）。"""
    from app.services.blueprint_service import get_story_blueprint, save_story_blueprint
    from app.services.chapter_v2_pipeline import _parse_profile_characters

    profile_chars = _parse_profile_characters(raw_profiles)
    if not profile_chars:
        return
    bp = get_story_blueprint(db, story_id)
    if not bp:
        return
    chars = list(bp.get("characters_state") or [])
    by_name = {
        str(c.get("name") or "").strip(): c
        for c in chars
        if isinstance(c, dict) and str(c.get("name") or "").strip()
    }
    changed = False
    for prof in profile_chars:
        name = str(prof.get("name") or "").strip()[:60]
        if not name:
            continue
        has_voice_key = "speechHabit" in prof or "voiceSample" in prof
        habit = str(prof.get("speechHabit") or "").strip()[:120]
        sample = str(prof.get("voiceSample") or "").strip()[:120]
        target = by_name.get(name)
        if target is None:
            if not (habit or sample):
                continue
            target = {"name": name, "role": "", "state": ""}
            chars.append(target)
            by_name[name] = target
            changed = True
        if has_voice_key or habit or sample:
            if target.get("speech_habit", "") != habit:
                target["speech_habit"] = habit
                changed = True
            if target.get("voice_sample", "") != sample:
                target["voice_sample"] = sample
                changed = True
    if changed:
        bp["characters_state"] = chars
        save_story_blueprint(db, story_id, bp, base_version=bp.get("version"))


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
    _sync_character_voices_to_blueprint(db, story.id, text)
    db.commit()
    return {"ok": True}
