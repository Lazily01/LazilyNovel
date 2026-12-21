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



def _fallback_characters_from_blueprint(db: Session, story_id: int) -> str:
    """当 Story.character_profiles 为空时，从蓝图/圣经生成只读默认角色 JSON 供统一角色面板直接展示编辑（不写库）。"""
    import json

    from app.services.blueprint_service import get_story_blueprint
    from app.services.story_service import get_story_bible

    bp = get_story_blueprint(db, story_id) or {}
    bible = get_story_bible(db, story_id) or {}
    hero = bible.get("protagonist") if isinstance(bible, dict) and isinstance(bible.get("protagonist"), dict) else {}
    hero_name = str(hero.get("name") or "").strip()

    items: list[dict] = []
    seen: set[str] = set()
    for idx, c in enumerate(bp.get("characters_state") or []):
        if not isinstance(c, dict):
            continue
        name = str(c.get("name") or "").strip()
        if not name or name in seen:
            continue
        seen.add(name)
        role_raw = str(c.get("role_type") or c.get("role") or "").strip().lower()
        is_main = idx == 0 or "protagonist" in role_raw or "主" in role_raw
        is_hero = hero_name and name == hero_name
        bg_parts = []
        if is_hero:
            for label, k in (("欲望", "desire"), ("恐惧", "fear"), ("驱动", "drive"), ("弧线", "arc")):
                val = str(hero.get(k) or "").strip()
                if val:
                    bg_parts.append(f"{label}：{val}")
        personality = str((hero.get("personality") if is_hero else "") or c.get("state") or "").strip()
        items.append({
            "id": str(c.get("character_id") or f"bp-{idx + 1}"),
            "name": name,
            "roleType": "main" if is_main else "secondary",
            "gender": "未知",
            "tag": str(c.get("role") or ("主角" if is_main else "配角")).strip()[:24],
            "personality": personality[:200],
            "background": "；".join(bg_parts)[:400],
            "innerConflict": str((hero.get("inner_conflict") if is_hero else "") or c.get("inner_conflict") or "").strip()[:240],
            "painPoint": str((hero.get("pain_point") if is_hero else "") or c.get("pain_point") or "").strip()[:240],
            "speechHabit": str(c.get("speech_habit") or (hero.get("speech") if is_hero else "") or "").strip()[:120],
            "voiceSample": str(c.get("voice_sample") or "").strip()[:120],
        })
    if not items:
        return ""
    return json.dumps({"version": 1, "characters": items}, ensure_ascii=False, indent=2)


# ─── 故事级角色设定 ────────────────────────────────
@router.get("/{story_id}/characters")
def get_story_characters(
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
):
    raw = (story.character_profiles or "").strip()
    if raw:
        return {"characters": raw}
    return {"characters": _fallback_characters_from_blueprint(db, story.id)}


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
