"""通用写作草稿 CRUD。"""
from __future__ import annotations

import re

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.deps import get_current_user, get_db
from app.exceptions import NotFound
from app.models.general_draft import GeneralDraft
from app.models.user import User

router = APIRouter(prefix="/api/general-drafts", tags=["general-drafts"], dependencies=[Depends(get_current_user)])


# ─── Schemas ─────────────────────────────────────────

class DraftOut(BaseModel):
    id: int
    template_key: str
    title: str
    content_html: str
    word_count: int
    created_at: str
    updated_at: str

    model_config = {"from_attributes": True}


class DraftUpsertIn(BaseModel):
    content_html: str = ""
    title: str | None = None


# ─── 辅助 ────────────────────────────────────────────

def _count_words(html: str) -> int:
    """粗略统计中文字符 + 英文单词数。"""
    text = re.sub(r"<[^>]+>", "", html)
    chinese = len(re.findall(r"[\u4e00-\u9fff]", text))
    english = len(re.findall(r"[a-zA-Z]+", text))
    return chinese + english


def _serialize(draft: GeneralDraft) -> dict:
    return {
        "id": draft.id,
        "template_key": draft.template_key,
        "title": draft.title,
        "content_html": draft.content_html or "",
        "word_count": draft.word_count,
        "created_at": draft.created_at.isoformat() if draft.created_at else "",
        "updated_at": draft.updated_at.isoformat() if draft.updated_at else "",
    }


# ─── 路由 ────────────────────────────────────────────

@router.get("")
def list_drafts(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """列出当前用户所有草稿（按 updated_at 降序）。"""
    drafts = (
        db.query(GeneralDraft)
        .filter(GeneralDraft.user_id == user.id)
        .order_by(GeneralDraft.updated_at.desc())
        .all()
    )
    return [_serialize(d) for d in drafts]


@router.get("/{draft_id}")
def get_draft(
    draft_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """获取单条草稿。"""
    draft = (
        db.query(GeneralDraft)
        .filter(GeneralDraft.id == draft_id, GeneralDraft.user_id == user.id)
        .first()
    )
    if not draft:
        raise NotFound("草稿不存在")
    return _serialize(draft)


@router.put("/{template_key}")
def upsert_draft(
    template_key: str,
    payload: DraftUpsertIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """创建或更新草稿（按 template_key upsert）。"""
    draft = (
        db.query(GeneralDraft)
        .filter(GeneralDraft.user_id == user.id, GeneralDraft.template_key == template_key)
        .first()
    )
    word_count = _count_words(payload.content_html)

    if draft:
        draft.content_html = payload.content_html
        draft.word_count = word_count
        if payload.title is not None:
            draft.title = payload.title
    else:
        draft = GeneralDraft(
            user_id=user.id,
            template_key=template_key,
            title=payload.title or "未命名草稿",
            content_html=payload.content_html,
            word_count=word_count,
        )
        db.add(draft)

    db.commit()
    db.refresh(draft)
    return _serialize(draft)


@router.delete("/{draft_id}")
def delete_draft(
    draft_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """删除草稿。"""
    draft = (
        db.query(GeneralDraft)
        .filter(GeneralDraft.id == draft_id, GeneralDraft.user_id == user.id)
        .first()
    )
    if not draft:
        raise NotFound("草稿不存在")
    db.delete(draft)
    db.commit()
    return {"ok": True}
