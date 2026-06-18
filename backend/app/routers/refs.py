"""参考图（垫图）路由 —— 三层：故事 / 章节 / 资产组（设定组）。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.storage import ALLOWED_IMAGE_SUFFIXES, storage
from app.deps import (
    get_current_user,
    get_db,
    get_owned_asset_group,
    get_owned_chapter,
    get_owned_story,
)
from app.exceptions import BadRequest, Conflict
from app.models.chapter import Chapter
from app.models.story import Story, StoryAssetGroup
from app.models.user import User
from app.services import story_service
from app.services.paths import (
    asset_group_ref_dir,
    asset_group_ref_relpath,
    chapter_ref_dir,
    chapter_ref_relpath,
    from_db_image_path,
    story_ref_dir,
    story_ref_relpath,
)
from app.utils.images import (
    decode_base64_png,
    is_safe_image_filename,
    random_image_filename,
)

router = APIRouter(prefix="/api", tags=["refs"], dependencies=[Depends(get_current_user)])


def _serialize(rel_dir: str) -> list[dict]:
    out: list[dict] = []
    for rel in storage.list_files(rel_dir, ALLOWED_IMAGE_SUFFIXES):
        path = storage.resolve(rel)
        out.append(
            {
                "filename": path.name,
                "image_path": f"manga_outputs/{rel}",
                "size_kb": round(path.stat().st_size / 1024),
            }
        )
    return out


def _save_uploaded_ref(rel_dir: str, img_bytes: bytes, max_count: int) -> None:
    existing = storage.list_files(rel_dir, ALLOWED_IMAGE_SUFFIXES)
    if len(existing) >= max_count:
        raise Conflict(f"Maximum {max_count} reference images allowed")
    filename = random_image_filename("ref")
    storage.write_bytes(f"{rel_dir}/{filename}", img_bytes)


def _serialize_story_refs(story: Story) -> list[dict]:
    images = _serialize(story_ref_dir(story.id))
    if story.ref_image:
        rel = from_db_image_path(story.ref_image)
        if rel and storage.exists(rel):
            path = storage.resolve(rel)
            images.insert(
                0,
                {
                    "filename": path.name,
                    "image_path": story.ref_image,
                    "size_kb": round(path.stat().st_size / 1024),
                },
            )
    return images


# ─── 故事级 ─────────────────────────────────────────
@router.get("/stories/{story_id}/ref-images")
def list_story_refs(story: Story = Depends(get_owned_story)):
    return {
        "images": _serialize_story_refs(story),
        "max": settings.max_ref_images_per_level,
    }


@router.post("/stories/{story_id}/ref-images")
async def add_story_ref(
    request: Request,
    story: Story = Depends(get_owned_story),
):
    body = await request.json()
    img_bytes = decode_base64_png(body.get("image", ""))
    _save_uploaded_ref(story_ref_dir(story.id), img_bytes, settings.max_ref_images_per_level)
    return {
        "images": _serialize_story_refs(story),
        "max": settings.max_ref_images_per_level,
    }


@router.delete("/stories/{story_id}/ref-images/{filename}")
def delete_story_ref(
    filename: str,
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
):
    if not is_safe_image_filename(filename):
        raise BadRequest("invalid filename")
    if story.ref_image and story.ref_image.endswith(filename):
        rel = from_db_image_path(story.ref_image)
        if rel:
            storage.delete(rel)
        story.ref_image = None
        db.commit()
    else:
        storage.delete(story_ref_relpath(story.id, filename))
    return {
        "images": _serialize_story_refs(story),
        "max": settings.max_ref_images_per_level,
    }


# ─── 章节级（含 fallback 链） ────────────────────────
def _serialize_chapter_own_refs(chapter: Chapter) -> list[dict]:
    images = _serialize(chapter_ref_dir(chapter.id))
    if chapter.ref_image:
        rel = from_db_image_path(chapter.ref_image)
        if rel and storage.exists(rel):
            path = storage.resolve(rel)
            images.insert(
                0,
                {
                    "filename": path.name,
                    "image_path": chapter.ref_image,
                    "size_kb": round(path.stat().st_size / 1024),
                },
            )
    return images


@router.get("/chapters/{chapter_id}/ref-images")
def list_chapter_refs(chapter: Chapter = Depends(get_owned_chapter)):
    chap_imgs = _serialize_chapter_own_refs(chapter)
    if chap_imgs:
        return {
            "images": chap_imgs,
            "source": "chapter",
            "max": settings.max_ref_images_per_level,
        }

    group = chapter.asset_group
    if group:
        group_imgs = _serialize(asset_group_ref_dir(group.id))
        if group_imgs:
            return {
                "images": group_imgs,
                "source": "asset_group",
                "group_id": group.id,
                "group_name": group.name,
                "max": settings.max_ref_images_per_level,
            }

    if chapter.story:
        return {
            "images": _serialize_story_refs(chapter.story),
            "source": "story",
            "max": settings.max_ref_images_per_level,
        }
    return {"images": [], "source": "none", "max": settings.max_ref_images_per_level}


@router.post("/chapters/{chapter_id}/ref-images")
async def add_chapter_ref(
    request: Request,
    chapter: Chapter = Depends(get_owned_chapter),
):
    body = await request.json()
    img_bytes = decode_base64_png(body.get("image", ""))
    _save_uploaded_ref(chapter_ref_dir(chapter.id), img_bytes, settings.max_ref_images_per_level)
    return list_chapter_refs(chapter)


@router.delete("/chapters/{chapter_id}/ref-images/{filename}")
def delete_chapter_ref(
    filename: str,
    chapter: Chapter = Depends(get_owned_chapter),
    db: Session = Depends(get_db),
):
    if not is_safe_image_filename(filename):
        raise BadRequest("invalid filename")
    if chapter.ref_image and chapter.ref_image.endswith(filename):
        rel = from_db_image_path(chapter.ref_image)
        if rel:
            storage.delete(rel)
        chapter.ref_image = None
        db.commit()
    else:
        storage.delete(chapter_ref_relpath(chapter.id, filename))
    return list_chapter_refs(chapter)


# ─── 资产组（设定组） ──────────────────────────────
def _default_group_payload(story: Story) -> dict:
    refs = _serialize_story_refs(story)
    characters = (story.character_profiles or "").strip()
    return {
        "id": None,
        "name": "默认组",
        "is_default": True,
        "character_profiles": characters,
        "has_character_profiles": bool(characters),
        "ref_images": refs,
        "ref_count": len(refs),
    }


def _group_payload(group: StoryAssetGroup) -> dict:
    refs = _serialize(asset_group_ref_dir(group.id))
    characters = (group.character_profiles or "").strip()
    return {
        "id": group.id,
        "name": group.name,
        "is_default": False,
        "character_profiles": characters,
        "has_character_profiles": bool(characters),
        "ref_images": refs,
        "ref_count": len(refs),
    }


def _all_groups_payload(story: Story) -> list[dict]:
    return [_default_group_payload(story)] + [_group_payload(g) for g in story.asset_groups]


@router.get("/stories/{story_id}/asset-groups")
def list_asset_groups(story: Story = Depends(get_owned_story)):
    return {
        "groups": _all_groups_payload(story),
        "max": settings.max_ref_images_per_level,
    }


@router.post("/stories/{story_id}/asset-groups")
async def create_asset_group(
    request: Request,
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    body = await request.json()
    group = StoryAssetGroup(
        user_id=user.id,
        story_id=story.id,
        name=story_service.parse_asset_group_name(body, f"设定组 {len(story.asset_groups) + 1}"),
        character_profiles=(
            story_service.parse_character_profile(body, max_chars=settings.max_character_profile_chars)
            if "characters" in body
            else ""
        ),
    )
    db.add(group)
    db.commit()
    db.refresh(group)
    db.refresh(story)
    return {"group": _group_payload(group), "groups": _all_groups_payload(story)}


@router.put("/stories/{story_id}/asset-groups/{group_id}")
async def update_asset_group(
    request: Request,
    group: StoryAssetGroup = Depends(get_owned_asset_group),
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
):
    body = await request.json()
    if "name" in body:
        group.name = story_service.parse_asset_group_name(body, group.name)
    if "characters" in body:
        group.character_profiles = story_service.parse_character_profile(
            body, max_chars=settings.max_character_profile_chars
        )
    db.commit()
    db.refresh(group)
    db.refresh(story)
    return {"group": _group_payload(group), "groups": _all_groups_payload(story)}


@router.delete("/stories/{story_id}/asset-groups/{group_id}")
def delete_asset_group(
    group: StoryAssetGroup = Depends(get_owned_asset_group),
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
):
    group_id = group.id
    db.query(Chapter).filter(Chapter.asset_group_id == group_id).update(
        {Chapter.asset_group_id: None}
    )
    db.delete(group)
    db.commit()
    storage.delete_tree(f"asset_groups/group_{group_id}")
    db.refresh(story)
    return {"groups": _all_groups_payload(story)}


@router.get("/stories/{story_id}/asset-groups/{group_id}/ref-images")
def list_group_refs(group: StoryAssetGroup = Depends(get_owned_asset_group)):
    return {
        "images": _serialize(asset_group_ref_dir(group.id)),
        "max": settings.max_ref_images_per_level,
    }


@router.post("/stories/{story_id}/asset-groups/{group_id}/ref-images")
async def add_group_ref(
    request: Request,
    group: StoryAssetGroup = Depends(get_owned_asset_group),
):
    body = await request.json()
    img_bytes = decode_base64_png(body.get("image", ""))
    _save_uploaded_ref(asset_group_ref_dir(group.id), img_bytes, settings.max_ref_images_per_level)
    return {
        "images": _serialize(asset_group_ref_dir(group.id)),
        "max": settings.max_ref_images_per_level,
    }


@router.delete("/stories/{story_id}/asset-groups/{group_id}/ref-images/{filename}")
def delete_group_ref(
    filename: str,
    group: StoryAssetGroup = Depends(get_owned_asset_group),
):
    if not is_safe_image_filename(filename):
        raise BadRequest("invalid filename")
    storage.delete(asset_group_ref_relpath(group.id, filename))
    return {
        "images": _serialize(asset_group_ref_dir(group.id)),
        "max": settings.max_ref_images_per_level,
    }


# ─── 章节绑定哪个资产组 ──────────────────────────
@router.get("/chapters/{chapter_id}/asset-group")
def get_chapter_asset_group(chapter: Chapter = Depends(get_owned_chapter)):
    return {
        "selected_group_id": chapter.asset_group_id,
        "groups": _all_groups_payload(chapter.story),
        "max": settings.max_ref_images_per_level,
    }


@router.put("/chapters/{chapter_id}/asset-group")
async def set_chapter_asset_group(
    request: Request,
    chapter: Chapter = Depends(get_owned_chapter),
    db: Session = Depends(get_db),
):
    body = await request.json()
    raw = body.get("group_id")
    if raw in (None, "", 0, "0"):
        chapter.asset_group_id = None
    else:
        try:
            gid = int(raw)
        except (TypeError, ValueError) as exc:
            raise BadRequest("group_id must be a number") from exc
        # 校验 group 属于同一 story 和当前用户
        story_service.require_asset_group(db, chapter.story_id, gid)
        group = db.get(StoryAssetGroup, gid)
        if group and group.user_id and chapter.user_id and group.user_id != chapter.user_id:
            raise BadRequest("Asset group does not belong to current user")
        chapter.asset_group_id = gid
    db.commit()
    db.refresh(chapter)
    return {
        "selected_group_id": chapter.asset_group_id,
        "groups": _all_groups_payload(chapter.story),
        "max": settings.max_ref_images_per_level,
    }
