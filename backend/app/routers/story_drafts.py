"""历史建书 API：创作快照存取。"""
from __future__ import annotations

import json

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.deps import get_current_user, get_db
from app.exceptions import BadRequest, NotFound
from app.models.story_draft import StoryDraft
from shared.models.user import User

router = APIRouter(prefix="/api/story-drafts", tags=["story-drafts"], dependencies=[Depends(get_current_user)])

KINDS = ("market_candidates", "market_dissect", "gen_wizard")
_MAX_KEEP = 50


class StoryDraftIn(BaseModel):
    kind: str
    title: str
    payload: dict


class StoryDraftMarkIn(BaseModel):
    status: str = "created"
    story_id: int | None = None
    # 2026-09-27：允许补充 payload/title。花过 token 的产物（如市场全书规划）
    # 不得只存浏览器本地——生成完成后前端把 planOutline 补进云端快照，
    # 换浏览器/清缓存也能恢复，不再让作者为同一段规划花第二次钱。
    payload: dict | None = None
    title: str | None = None


def _out(d: StoryDraft) -> dict:
    return {
        "id": d.id,
        "kind": d.kind,
        "title": d.title,
        "story_id": d.story_id,
        "status": d.status,
        "created_at": str(d.created_at),
        "updated_at": str(d.updated_at),
    }


@router.post("")
def save_draft(body: StoryDraftIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """保存一份创作快照（候选/规划生成后调用）。上限50份，超出删最旧。"""
    if body.kind not in KINDS:
        raise BadRequest("kind 仅支持 market_candidates / market_dissect / gen_wizard")
    if not body.title.strip():
        title = "未命名"
    else:
        title = body.title.strip()[:255]
    d = StoryDraft(
        user_id=user.id,
        kind=body.kind,
        title=title,
        payload=json.dumps(body.payload, ensure_ascii=False),
    )
    db.add(d)
    db.flush()
    # 超量裁剪：按 id 顺序删除最旧的
    stale = (
        db.query(StoryDraft.id)
        .filter(StoryDraft.user_id == user.id)
        .order_by(StoryDraft.id.desc())
        .offset(_MAX_KEEP)
        .all()
    )
    if stale:
        db.query(StoryDraft).filter(StoryDraft.id.in_([s[0] for s in stale])).delete(
            synchronize_session=False
        )
    db.commit()
    db.refresh(d)
    return _out(d)


@router.get("")
def list_drafts(kind: str = "", db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """历史列表（按更新时间倒序）；kind 可选过滤。"""
    q = db.query(StoryDraft).filter(StoryDraft.user_id == user.id)
    if kind:
        q = q.filter(StoryDraft.kind == kind)
    rows = q.order_by(StoryDraft.updated_at.desc()).limit(_MAX_KEEP).all()
    return [{"id": r.id, "kind": r.kind, "title": r.title, "story_id": r.story_id,
             "status": r.status, "created_at": str(r.created_at), "updated_at": str(r.updated_at)}
            for r in rows]


@router.get("/{draft_id}")
def get_draft(draft_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """取快照全文（恢复用）。"""
    d = db.query(StoryDraft).filter(
        StoryDraft.id == draft_id, StoryDraft.user_id == user.id
    ).first()
    if d is None:
        raise NotFound("快照不存在")
    try:
        payload = json.loads(d.payload or "{}")
    except json.JSONDecodeError:
        payload = {}
    return {"id": d.id, "kind": d.kind, "title": d.title, "story_id": d.story_id,
            "status": d.status, "payload": payload}


@router.patch("/{draft_id}")
def mark_draft(draft_id: int, body: StoryDraftMarkIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """标记建书完成（status=created + story_id）、废弃，或补充/覆盖 payload（云端补规划）。"""
    d = db.query(StoryDraft).filter(
        StoryDraft.id == draft_id, StoryDraft.user_id == user.id
    ).with_for_update().first()
    if d is None:
        raise NotFound("快照不存在")
    if d.kind == "gen_wizard" and d.status == "created" and body.status == "pending":
        raise BadRequest("该方案已建书，不能再覆盖为候选草稿")
    d.status = body.status
    if body.story_id is not None:
        d.story_id = body.story_id
    if body.payload is not None:
        d.payload = json.dumps(body.payload, ensure_ascii=False)
    if body.title is not None and body.title.strip():
        d.title = body.title.strip()[:255]
    db.commit()
    db.refresh(d)
    return _out(d)
