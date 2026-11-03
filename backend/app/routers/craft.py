"""作品规划材料只读接口。

材料由一句话建书、卷末滚动和写作工具写入；创作工作流页面已退役，
世界观与写作锚点仍从这里读取确认表、角色 DNA、节拍表和连续性账本。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.deps import get_current_user, get_db, get_owned_story
from app.models.craft_doc import CraftDoc
from shared.models.story import Story
from shared.models.user import User

router = APIRouter(prefix="/api/stories", tags=["craft"], dependencies=[Depends(get_current_user)])

KINDS = ("confirmation", "dna", "beats", "progress")
KIND_TITLES = {
    "confirmation": "故事规划确认表",
    "dna": "角色 DNA 档案",
    "beats": "情绪节拍表",
    "progress": "创作进度汇总",
}


class CraftDocOut(BaseModel):
    story_id: int
    kind: str
    title: str
    content: str
    updated_at: str


def _serialize(doc: CraftDoc | None, story_id: int, kind: str) -> CraftDocOut:
    return CraftDocOut(
        story_id=story_id,
        kind=kind,
        title=doc.title if doc else KIND_TITLES[kind],
        content=doc.content or "" if doc else "",
        updated_at=doc.updated_at.isoformat() if doc and doc.updated_at else "",
    )


@router.get("/{story_id}/craft/{kind}")
def get_craft_doc(
    kind: str,
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    if kind not in KINDS:
        from app.exceptions import BadRequest
        raise BadRequest(f"未知的创作材料类型：{kind}")
    doc = db.query(CraftDoc).filter(
        CraftDoc.story_id == story.id, CraftDoc.user_id == user.id, CraftDoc.kind == kind
    ).first()
    return _serialize(doc, story.id, kind)
