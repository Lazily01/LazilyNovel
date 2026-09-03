"""纯文风抽取 + 文风约束 CRUD（story 域：style）。

从 app/routers/stories.py（1068 行）按业务域拆分（拆上帝模块）。
对外 API 契约与路由声明顺序保持不变；router 实例在 _router.py。
"""

import json as _json

from fastapi import Depends
from pydantic import BaseModel as _BM
from sqlalchemy.orm import Session

from app.deps import get_db, get_owned_story, get_text_config
from shared.models.story import Story
from app.services.style_service import extract_style_constraint
from app.services.text_model import TextModelConfig

from app.routers.stories._router import logger, router  # noqa: F401  (router 供装饰器使用)



class StyleExtractIn(_BM):
    text: str


# 静态路径必须声明在 /{story_id} 参数路由之前（FastAPI 按声明顺序匹配，
# 否则 POST /api/stories/extract-style 会撞上 /{story_id} 返回 405）。
@router.post("/extract-style")
async def extract_style(
    body: StyleExtractIn,
    cfg: TextModelConfig = Depends(get_text_config),
):
    """纯文风提取，不写库（H13：拆书工具原来借 PUT style-constraint 做提取载体，
    会把提取结果持久化到被借作品的 style_constraint，污染该作品）。"""
    if not body.text.strip():
        return {"ok": False, "error": "请提供文本"}
    constraint = await extract_style_constraint(body.text, cfg)
    return {"ok": True, "constraint": constraint}


# ─── 文风约束 CRUD ─────────────────────────────────
# json / TextModelConfig / extract_style_constraint / get_text_config 已在文件顶部 import


class StyleConstraintIn(_BM):
    text: str = ""  # 可选：传入文本则提取，否则直接存 constraint
    constraint: dict | None = None


@router.get("/{story_id}/style-constraint")
def get_style_constraint(story: Story = Depends(get_owned_story)):
    if not story.style_constraint:
        return {"constraint": None}
    try:
        return {"constraint": _json.loads(story.style_constraint)}
    except Exception:
        return {"constraint": None}


@router.put("/{story_id}/style-constraint")
async def set_style_constraint(
    body: StyleConstraintIn,
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
    cfg: TextModelConfig = Depends(get_text_config),
):
    if body.constraint:
        constraint = body.constraint
    elif body.text:
        constraint = await extract_style_constraint(body.text, cfg)
    else:
        return {"ok": False, "error": "请提供 text 或 constraint"}
    story.style_constraint = _json.dumps(constraint, ensure_ascii=False)
    db.commit()
    return {"ok": True, "constraint": constraint}


@router.delete("/{story_id}/style-constraint")
def delete_style_constraint(
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
):
    story.style_constraint = None
    db.commit()
    return {"ok": True}
