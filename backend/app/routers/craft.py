"""五阶段创作工作流（借鉴 novel-writer 方法论）。

- 创作材料：故事级 Markdown 文档（确认表 / 角色DNA / 情绪节拍表 / 进度汇总），upsert。
- AI 生成：基于确认表 + 大纲 + 故事信息，一键生成角色 DNA / 情绪节拍表。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.deps import get_current_user, get_db, get_owned_story, get_text_config
from app.models.craft_doc import CraftDoc
from shared.models.story import Story
from shared.models.user import User
from app.services.prompts import CRAFT_BEATS_PROMPT, CRAFT_DNA_PROMPT
from app.services.text_model import TextModelConfig, complete_chat

router = APIRouter(prefix="/api/stories", tags=["craft"], dependencies=[Depends(get_current_user)])

KINDS = ("confirmation", "dna", "beats", "progress")
GENERATABLE_KINDS = ("dna", "beats")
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


@router.post("/{story_id}/craft/{kind}/generate")
async def generate_craft_doc(
    kind: str,
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    cfg: TextModelConfig = Depends(get_text_config),
):
    """AI 一键生成创作材料（角色 DNA / 情绪节拍表），返回 Markdown，不落库（前端确认后保存）。"""
    from app.exceptions import BadRequest
    if kind not in GENERATABLE_KINDS:
        raise BadRequest(f"该类型不支持 AI 生成：{kind}")

    from app.services.outline_service import parse_outline

    outline_lines: list[str] = []
    for n in parse_outline(story.plots or []):
        text = str(n.get("text") or "").strip()
        if text:
            outline_lines.append(f"{'  ' * (1 if n.get('parentId') else 0)}- {text[:120]}")
    outline_text = "\n".join(outline_lines)[:4000] or "（这部作品还没有大纲）"

    conf_doc = db.query(CraftDoc).filter(
        CraftDoc.story_id == story.id, CraftDoc.user_id == user.id, CraftDoc.kind == "confirmation"
    ).first()

    context = (
        f"作品：《{story.title}》\n"
        f"类型：{story.genre or '（未定）'}\n"
        f"简介：{(story.description or '')[:600]}\n\n"
        f"【故事规划确认表】\n{(conf_doc.content or '（还没有确认表）')[:1500]}\n\n"
        f"【大纲】\n{outline_text}"
    )
    prompt = CRAFT_DNA_PROMPT if kind == "dna" else CRAFT_BEATS_PROMPT
    raw = await complete_chat(
        [
            {"role": "system", "content": prompt},
            {"role": "user", "content": f"请基于以下作品材料生成完整文档：\n\n{context}"},
        ],
        cfg,
        max_tokens=8192,
        timeout=300,
    )
    return {"content": raw.strip()}
