"""提示词模板路由：官方预设 + 用户自定义（风格层，增量注入写作引擎）。

三栏目（对齐白梦写作的模板库）：
- public   公开模板：官方 + 用户公开分享的（他人模板可收藏，不可修改）；
- favorites 收藏模板；
- mine     自定义模板（我的，含未公开的）。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.deps import get_current_user, get_db, get_owned_story
from app.exceptions import BadRequest, NotFound
from app.models.prompt_template import (
    KIND_CUSTOM,
    KIND_OFFICIAL,
    PromptTemplate,
    PromptTemplateFavorite,
)
from shared.models.story import Story
from shared.models.user import User

logger = get_logger("routers.prompt_templates")

router = APIRouter(prefix="/api", tags=["prompt-templates"], dependencies=[Depends(get_current_user)])


# ─── Schema ─────────────────────────────────────────
class TemplateOut(BaseModel):
    id: int
    name: str
    description: str
    content: str
    tags: str
    kind: str
    creator_id: int | None
    author_name: str
    is_public: bool
    favorited: bool
    usage_count: int
    created_at: str
    updated_at: str


class TemplateCreateIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    description: str = Field("", max_length=500)
    content: str = Field(..., min_length=1, max_length=20000)
    tags: str = Field("", max_length=200)
    is_public: bool = False


class TemplateUpdateIn(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=100)
    description: str | None = Field(None, max_length=500)
    content: str | None = Field(None, min_length=1, max_length=20000)
    tags: str | None = Field(None, max_length=200)
    is_public: bool | None = None


class TemplatePublishIn(BaseModel):
    is_public: bool = True


class TemplateFavoriteIn(BaseModel):
    favorited: bool = True


class TemplateApplyIn(BaseModel):
    template_id: int | None = None  # None = 取消选择（回到默认去AI味规则）


def _clean_text(value: str, field: str) -> str:
    """strip 后校验非空（防纯空格绕过 min_length）。"""
    cleaned = (value or "").strip()
    if not cleaned:
        raise BadRequest(f"{field}不能为空")
    return cleaned


def _author_names(db: Session, creator_ids: set[int | None]) -> dict[int | None, str]:
    """模板作者显示名：官方=「官方」，用户=昵称或用户名。"""
    names: dict[int | None, str] = {None: "官方"}
    ids = [i for i in creator_ids if i is not None]
    if ids:
        for u in db.query(User).filter(User.id.in_(ids)).all():
            names[u.id] = (u.nickname or u.username or f"用户{u.id}").strip()
    return names


def _tpl_out(
    db: Session,
    t: PromptTemplate,
    *,
    author_names: dict[int | None, str],
    favorite_ids: set[int],
) -> TemplateOut:
    return TemplateOut(
        id=t.id,
        name=t.name,
        description=t.description or "",
        content=t.content,
        tags=t.tags or "",
        kind=t.kind,
        creator_id=t.creator_id,
        author_name=author_names.get(t.creator_id, "用户"),
        is_public=bool(t.is_public),
        favorited=t.id in favorite_ids,
        usage_count=t.usage_count,
        created_at=t.created_at.isoformat() if t.created_at else "",
        updated_at=t.updated_at.isoformat() if t.updated_at else "",
    )


def _serialize_rows(db: Session, rows: list[PromptTemplate], user: User) -> list[TemplateOut]:
    creator_ids = {t.creator_id for t in rows}
    names = _author_names(db, creator_ids)
    fav_ids = {
        f.template_id
        for f in db.query(PromptTemplateFavorite)
        .filter(
            PromptTemplateFavorite.user_id == user.id,
            PromptTemplateFavorite.template_id.in_([t.id for t in rows]),
        )
        .all()
    }
    return [_tpl_out(db, t, author_names=names, favorite_ids=fav_ids) for t in rows]


# ─── CRUD（三栏目） ─────────────────────────────────
@router.get("/prompt-templates", response_model=list[TemplateOut])
def list_templates(
    scope: str = Query("public", pattern="^(public|favorites|mine)$"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """模板列表（三栏目）。

    public：官方 + 他人公开的（is_public=True 的自定义）；
    favorites：我收藏的；
    mine：我的全部自定义（含未公开）。
    官方预设由 lifespan 启动时 seed，这里只读。
    """
    if scope == "public":
        query = db.query(PromptTemplate).filter(
            (PromptTemplate.kind == KIND_OFFICIAL) | (PromptTemplate.is_public.is_(True))
        )
        query = query.order_by(PromptTemplate.usage_count.desc(), PromptTemplate.id.asc())
    elif scope == "favorites":
        query = (
            db.query(PromptTemplate)
            .join(
                PromptTemplateFavorite,
                PromptTemplateFavorite.template_id == PromptTemplate.id,
            )
            .filter(PromptTemplateFavorite.user_id == user.id)
            .order_by(PromptTemplateFavorite.created_at.desc())
        )
    else:  # mine
        query = (
            db.query(PromptTemplate)
            .filter(PromptTemplate.kind == KIND_CUSTOM, PromptTemplate.creator_id == user.id)
            .order_by(PromptTemplate.updated_at.desc())
        )
    rows = query.limit(200).all()
    return _serialize_rows(db, rows, user)


@router.post("/prompt-templates", response_model=TemplateOut)
def create_template(
    body: TemplateCreateIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """创建自定义模板（is_public=True 直接公开分享）。"""
    tpl = PromptTemplate(
        name=_clean_text(body.name, "名称"),
        description=body.description.strip(),
        content=_clean_text(body.content, "内容"),
        tags=body.tags.strip(),
        kind=KIND_CUSTOM,
        creator_id=user.id,
        is_public=body.is_public,
    )
    db.add(tpl)
    db.commit()
    db.refresh(tpl)
    return _serialize_rows(db, [tpl], user)[0]


def _get_editable_template(db: Session, template_id: int, user: User) -> PromptTemplate:
    tpl = db.get(PromptTemplate, template_id)
    if not tpl or (tpl.kind == KIND_CUSTOM and tpl.creator_id != user.id):
        raise NotFound("模板不存在")
    if tpl.kind == KIND_OFFICIAL:
        raise NotFound("官方模板不可修改")
    return tpl


@router.put("/prompt-templates/{template_id}", response_model=TemplateOut)
def update_template(
    template_id: int,
    body: TemplateUpdateIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """更新自己的自定义模板（官方模板不可改）。"""
    tpl = _get_editable_template(db, template_id, user)
    if body.name is not None:
        tpl.name = _clean_text(body.name, "名称")
    if body.description is not None:
        tpl.description = body.description.strip()
    if body.content is not None:
        tpl.content = _clean_text(body.content, "内容")
    if body.tags is not None:
        tpl.tags = body.tags.strip()
    if body.is_public is not None:
        tpl.is_public = body.is_public
    db.commit()
    db.refresh(tpl)
    return _serialize_rows(db, [tpl], user)[0]


@router.delete("/prompt-templates/{template_id}")
def delete_template(
    template_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """删除自己的自定义模板（收藏随之级联删除）。"""
    tpl = _get_editable_template(db, template_id, user)
    db.delete(tpl)
    db.commit()
    return {"ok": True}


# ─── 社区：公开 / 收藏 ─────────────────────────────
@router.post("/prompt-templates/{template_id}/publish", response_model=TemplateOut)
def publish_template(
    template_id: int,
    body: TemplatePublishIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """公开/下架自己的自定义模板（进入或退出「公开模板」栏目）。"""
    tpl = _get_editable_template(db, template_id, user)
    tpl.is_public = body.is_public
    db.commit()
    db.refresh(tpl)
    return _serialize_rows(db, [tpl], user)[0]


@router.post("/prompt-templates/{template_id}/favorite", response_model=TemplateOut)
def favorite_template(
    template_id: int,
    body: TemplateFavoriteIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """收藏 / 取消收藏（官方或他人公开模板）。"""
    tpl = db.get(PromptTemplate, template_id)
    if not tpl or (tpl.kind == KIND_CUSTOM and tpl.creator_id != user.id and not tpl.is_public):
        raise NotFound("模板不存在")
    fav = (
        db.query(PromptTemplateFavorite)
        .filter(
            PromptTemplateFavorite.user_id == user.id,
            PromptTemplateFavorite.template_id == template_id,
        )
        .first()
    )
    if body.favorited and not fav:
        db.add(PromptTemplateFavorite(user_id=user.id, template_id=template_id))
    elif not body.favorited and fav:
        db.delete(fav)
    db.commit()
    return _serialize_rows(db, [tpl], user)[0]


# ─── 应用到作品 ─────────────────────────────────────
@router.post("/stories/{story_id}/style-template")
def apply_template(
    body: TemplateApplyIn,
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """为作品选择风格模板（template_id=null 取消，回到默认规则）。"""
    if body.template_id is not None:
        tpl = db.get(PromptTemplate, body.template_id)
        if not tpl or (tpl.kind == KIND_CUSTOM and tpl.creator_id != user.id and not tpl.is_public):
            raise NotFound("模板不存在")
        # 幂等：同一作品重复应用同一模板不重复计数
        if story.style_template_id != tpl.id:
            tpl.usage_count += 1
    story.style_template_id = body.template_id
    db.commit()
    return {"ok": True, "style_template_id": story.style_template_id}
