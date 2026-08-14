"""
Story / Volume / Chapter / AssetGroup 业务逻辑。
- 包含 has_ref_image / has_character_profiles 计算（service 注入到 schema）
- 包含资产组三级 ref 解析
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.core.storage import ALLOWED_IMAGE_SUFFIXES, storage
from app.exceptions import BadRequest, NotFound
from app.models.chapter import Chapter
from app.models.story import Story, StoryAssetGroup, Volume
from app.services.paths import (
    asset_group_ref_dir,
    chapter_ref_dir,
    from_db_image_path,
    story_ref_dir,
)
from app.utils.helpers import parse_str_list


# ─── 通用 require ───────────────────────────────────
def require_story(db: Session, story_id: int) -> Story:
    s = db.get(Story, story_id)
    if not s:
        raise NotFound("Story not found")
    return s


def require_volume(db: Session, volume_id: int) -> Volume:
    v = db.get(Volume, volume_id)
    if not v:
        raise NotFound("Volume not found")
    return v


def require_chapter(db: Session, chapter_id: int) -> Chapter:
    c = db.get(Chapter, chapter_id)
    if not c:
        raise NotFound("Chapter not found")
    return c


def require_asset_group(db: Session, story_id: int, group_id: int) -> StoryAssetGroup:
    g = db.get(StoryAssetGroup, group_id)
    if not g or g.story_id != story_id:
        raise NotFound("Asset group not found")
    return g


# ─── 计算 has_ref_image（不再做磁盘 IO 散落，集中一处） ──
def _dir_has_image(rel_dir: str) -> bool:
    return bool(storage.list_files(rel_dir, ALLOWED_IMAGE_SUFFIXES))


def story_has_ref_image(story: Story) -> bool:
    if story.ref_image and storage.exists(from_db_image_path(story.ref_image) or ""):
        return True
    if _dir_has_image(story_ref_dir(story.id)):
        return True
    for group in story.asset_groups:
        if _dir_has_image(asset_group_ref_dir(group.id)):
            return True
    return False


def chapter_has_ref_image(chapter: Chapter) -> bool:
    if chapter.ref_image and storage.exists(from_db_image_path(chapter.ref_image) or ""):
        return True
    return _dir_has_image(chapter_ref_dir(chapter.id))


def story_has_character_profiles(story: Story) -> bool:
    if (story.character_profiles or "").strip():
        return True
    return any((g.character_profiles or "").strip() for g in story.asset_groups)


# ─── 序列化：ORM → dict（service 层填充计算字段） ──────
def serialize_story(story: Story) -> dict[str, Any]:
    # 书架统计：章节数 + 总字数 + 最近更新时间（chapters 由调用方 eager load）
    total_words = 0
    for ch in story.chapters:
        # 字数 = novel_content 纯文本长度（去掉 HTML 标签）
        content = ch.novel_content or ""
        total_words += len(re.sub(r"<[^>]+>", "", content))
    last_updated = max(
        (ch.updated_at for ch in story.chapters),
        default=story.updated_at,
    )
    return {
        "id": story.id,
        "title": story.title,
        "description": story.description or "",
        "cover_image": story.cover_image,
        "ref_image": story.ref_image,
        "has_character_profiles": story_has_character_profiles(story),
        "has_ref_image": story_has_ref_image(story),
        "has_style_constraint": bool(story.style_constraint),
        "length_type": story.length_type or "long",
        "perspective": story.perspective or "third",
        "audience": story.audience or "all",
        "genre": story.genre or "",
        "plots": parse_str_list(story.plots),
        "moods": parse_str_list(story.moods),
        "era": story.era or "",
        "created_at": story.created_at,
        # 书架统计（企业级信息密度：章节/字数/最近更新）
        "chapter_count": len(story.chapters),
        "total_words": total_words,
        "last_updated": last_updated,
    }


# ─── 卷管理 ────────────────────────────────────────
def ensure_default_volume(db: Session, story_id: int, *, user_id: int | None = None) -> Volume:
    """每个故事至少一个卷。返回末卷（用于挂载新章节的默认目标）。"""
    last = (
        db.query(Volume)
        .filter(Volume.story_id == story_id)
        .order_by(Volume.volume_number.desc())
        .first()
    )
    if last:
        return last
    vol = Volume(story_id=story_id, volume_number=1, title="第一卷", user_id=user_id)
    db.add(vol)
    db.commit()
    db.refresh(vol)
    return vol


def reorder_volumes(db: Session, story_id: int, items: list[dict[str, int]]) -> None:
    """两阶段写：先临时大数避免唯一约束冲突，再写目标。"""
    for idx, item in enumerate(items):
        vol = db.get(Volume, item["id"])
        if vol and vol.story_id == story_id:
            vol.volume_number = 100000 + idx
    db.commit()
    for item in items:
        vol = db.get(Volume, item["id"])
        if vol and vol.story_id == story_id:
            vol.volume_number = item["volume_number"]
    db.commit()


def reorder_chapters(db: Session, story_id: int, items: list[dict[str, int]]) -> None:
    for idx, item in enumerate(items):
        ch = db.get(Chapter, item["id"])
        if ch and ch.story_id == story_id:
            ch.chapter_number = 100000 + idx
    db.commit()
    for item in items:
        ch = db.get(Chapter, item["id"])
        if ch and ch.story_id == story_id:
            ch.volume_id = item["volume_id"]
            ch.chapter_number = item["chapter_number"]
    db.commit()


# ─── 角色设定加载（章节 → 资产组 → 故事，三层兜底） ──
def load_characters(chapter: Chapter) -> str:
    if chapter.character_profiles and chapter.character_profiles.strip():
        return chapter.character_profiles.strip()
    group = chapter.asset_group
    if group and group.character_profiles and group.character_profiles.strip():
        return group.character_profiles.strip()
    if chapter.story and chapter.story.character_profiles:
        return chapter.story.character_profiles.strip()
    return ""


# ─── 参考图加载（章节 → 资产组 → 故事） ───────────
def load_effective_ref_paths(chapter: Chapter) -> list[Path]:
    """漫画生成调用时实际用的参考图列表。"""
    chap_files = storage.list_files(chapter_ref_dir(chapter.id), ALLOWED_IMAGE_SUFFIXES)
    if chap_files:
        return [storage.resolve(p) for p in chap_files]
    if chapter.ref_image:
        rel = from_db_image_path(chapter.ref_image)
        if rel and storage.exists(rel):
            return [storage.resolve(rel)]

    group = chapter.asset_group
    if group:
        group_files = storage.list_files(asset_group_ref_dir(group.id), ALLOWED_IMAGE_SUFFIXES)
        if group_files:
            return [storage.resolve(p) for p in group_files]

    if chapter.story:
        story_files = storage.list_files(story_ref_dir(chapter.story_id), ALLOWED_IMAGE_SUFFIXES)
        if story_files:
            return [storage.resolve(p) for p in story_files]
        if chapter.story.ref_image:
            rel = from_db_image_path(chapter.story.ref_image)
            if rel and storage.exists(rel):
                return [storage.resolve(rel)]
    return []


# ─── 字段校验 helper ──────────────────────────────
def parse_character_profile(body: dict, *, max_chars: int) -> str:
    raw = body.get("characters", "")
    if not isinstance(raw, str):
        raise BadRequest("characters must be a string")
    text = raw.strip()
    if len(text) > max_chars:
        raise BadRequest(f"角色设定过长，最多 {max_chars} 字")
    return text


def parse_asset_group_name(body: dict, fallback: str = "设定组") -> str:
    raw = body.get("name", fallback)
    if not isinstance(raw, str):
        raise BadRequest("name must be a string")
    return (raw.strip() or fallback)[:120]
