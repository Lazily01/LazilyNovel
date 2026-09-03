"""卷管理。"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.deps import get_current_user, get_db, get_owned_story, get_owned_volume
from app.exceptions import BadRequest
from shared.models.chapter import Chapter
from shared.models.story import Story, Volume
from app.schemas.story import VolumeCreate, VolumeOut, VolumeReorderItem, VolumeUpdate
from app.services import story_service

story_router = APIRouter(prefix="/api/stories", tags=["volumes"], dependencies=[Depends(get_current_user)])
router = APIRouter(prefix="/api", tags=["volumes"], dependencies=[Depends(get_current_user)])


@story_router.get("/{story_id}/volumes", response_model=list[VolumeOut])
def list_volumes(
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
):
    story_service.ensure_default_volume(db, story.id, user_id=story.user_id)
    return (
        db.query(Volume)
        .filter(Volume.story_id == story.id)
        .order_by(Volume.volume_number)
        .all()
    )


@story_router.post("/{story_id}/volumes", response_model=VolumeOut)
def create_volume(
    body: VolumeCreate,
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
):
    last = (
        db.query(Volume.volume_number)
        .filter(Volume.story_id == story.id)
        .order_by(Volume.volume_number.desc())
        .first()
    )
    next_num = (last[0] + 1) if last else 1
    vol = Volume(
        user_id=story.user_id,
        story_id=story.id,
        volume_number=next_num,
        title=body.title or f"第{next_num}卷",
    )
    db.add(vol)
    db.commit()
    db.refresh(vol)
    return vol


@router.put("/volumes/{volume_id}", response_model=VolumeOut)
def update_volume(
    body: VolumeUpdate,
    vol: Volume = Depends(get_owned_volume),
    db: Session = Depends(get_db),
):
    if body.title is not None:
        vol.title = body.title
    db.commit()
    db.refresh(vol)
    return vol


@router.delete("/volumes/{volume_id}")
def delete_volume(
    vol: Volume = Depends(get_owned_volume),
    db: Session = Depends(get_db),
):
    story_id = vol.story_id
    others = (
        db.query(Volume)
        .filter(Volume.story_id == story_id, Volume.id != vol.id)
        .order_by(Volume.volume_number.desc())
        .all()
    )
    if not others:
        raise BadRequest("至少要保留一个卷")
    target = others[0]
    db.query(Chapter).filter(Chapter.volume_id == vol.id).update(
        {"volume_id": target.id}
    )
    db.delete(vol)
    db.commit()
    return {"ok": True, "moved_to_volume_id": target.id}


@story_router.post("/{story_id}/volumes/reorder", response_model=list[VolumeOut])
def reorder_volumes(
    items: list[VolumeReorderItem],
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
):
    # M11：reorder_volumes 两阶段写（先 100000+ 再目标值），重复序号会在第二阶段触发
    # UniqueConstraint 失败，但第一阶段已 commit，所有卷号停在 100000+ 中间态。提前校验。
    numbers = [i.volume_number for i in items]
    if len(numbers) != len(set(numbers)):
        raise BadRequest("卷序号不能重复")
    story_service.reorder_volumes(
        db,
        story.id,
        [{"id": i.id, "volume_number": i.volume_number} for i in items],
    )
    return (
        db.query(Volume)
        .filter(Volume.story_id == story.id)
        .order_by(Volume.volume_number)
        .all()
    )
