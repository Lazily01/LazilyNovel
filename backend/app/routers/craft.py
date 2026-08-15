"""六阶段创作工作流（借鉴 novel-writer 方法论）。

- 创作材料：故事级 Markdown 文档（确认表 / 角色DNA / 情绪节拍表 / 进度汇总），upsert。
- 分层润色：按 writing-and-revision.md 的固定顺序执行五层润色（LLM）。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.deps import get_current_user, get_db, get_owned_story, get_text_config
from app.models.craft_doc import CraftDoc
from app.models.story import Story
from app.models.user import User
from app.services.prompts import REVISION_LAYERS_PROMPT
from app.services.text_model import TextModelConfig, complete_chat

router = APIRouter(prefix="/api/stories", tags=["craft"], dependencies=[Depends(get_current_user)])

KINDS = ("confirmation", "dna", "beats", "progress")
KIND_TITLES = {
    "confirmation": "故事规划确认表",
    "dna": "角色 DNA 档案",
    "beats": "情绪节拍表",
    "progress": "创作进度汇总",
}


class CraftDocIn(BaseModel):
    kind: str
    content: str = Field(default="", max_length=200_000)


class CraftDocOut(BaseModel):
    story_id: int
    kind: str
    title: str
    content: str
    updated_at: str


class RevisionIn(BaseModel):
    html: str
    layers: list[str] = Field(default_factory=lambda: ["immersive", "deai", "pace", "dialogue", "environment"])
    target: int | None = None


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


@router.put("/{story_id}/craft/{kind}")
def save_craft_doc(
    kind: str,
    body: CraftDocIn,
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    if kind not in KINDS:
        from app.exceptions import BadRequest
        raise BadRequest(f"未知的创作材料类型：{kind}")
    if body.kind != kind:
        from app.exceptions import BadRequest
        raise BadRequest("路径与请求体的 kind 不一致")
    doc = db.query(CraftDoc).filter(
        CraftDoc.story_id == story.id, CraftDoc.user_id == user.id, CraftDoc.kind == kind
    ).first()
    if doc is None:
        doc = CraftDoc(
            user_id=user.id, story_id=story.id, kind=kind,
            title=KIND_TITLES[kind], content=body.content,
        )
        db.add(doc)
    else:
        doc.content = body.content
    db.commit()
    db.refresh(doc)
    return _serialize(doc, story.id, kind)


@router.post("/{story_id}/craft/revision")
async def run_layered_revision(
    body: RevisionIn,
    story: Story = Depends(get_owned_story),
    cfg: TextModelConfig = Depends(get_text_config),
):
    """五层润色（借鉴 novel-writer 分层润色，顺序不可变）。"""
    if not body.html or len(body.html) < 50:
        from app.exceptions import BadRequest
        raise BadRequest("正文太短，不足以润色")
    layer_names = " → ".join(body.layers)
    prompt = REVISION_LAYERS_PROMPT.format(layers=layer_names)
    raw = await complete_chat(
        [
            {"role": "system", "content": prompt},
            {"role": "user", "content": f"请按上述层次顺序润色以下章节正文，只输出润色后的正文（HTML 格式，保留段落结构）：\n\n{body.html}"},
        ],
        cfg,
        max_tokens=8192,
        timeout=300,
    )
    return {"html": raw.strip()}
