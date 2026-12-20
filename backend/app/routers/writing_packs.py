"""写作包查询端点：向导/书架拉取文风、平台、工作流定义。

放在 /api 前缀下且是静态字面量路径，与 /api/stories/{id} 无冲突。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from app.deps import get_current_user
from app.services import style_families, writing_packs

router = APIRouter(
    prefix="/api/writing-packs",
    tags=["writing-packs"],
    dependencies=[Depends(get_current_user)],
)

_MAX_ITEMS = 200


@router.get("")
def list_writing_packs(
    kind: str | None = Query(default=None, description="styles / platforms / workflows"),
    form: str | None = Query(default=None, description="novel / short / script"),
    with_body: bool = Query(default=True, description="是否返回指令正文（前端展示预览用）"),
):
    if kind is not None and kind not in (writing_packs.KIND_STYLES, writing_packs.KIND_PLATFORMS, writing_packs.KIND_WORKFLOWS):
        kind = None
    data = writing_packs.list_packs(kind=kind, form=form)
    for packs in data.values():
        del packs[_MAX_ITEMS:]
        if not with_body:
            for pack in packs:
                pack.pop("instructions", None)
    return data


@router.get("/style-families")
def list_style_families():
    """8 个声音家族 + voice_vector，供文风选择器分组使用。"""
    return {"families": style_families.list_families()}


@router.get("/{kind}/{pack_id}")
def get_writing_pack(kind: str, pack_id: str):
    if kind not in (writing_packs.KIND_STYLES, writing_packs.KIND_PLATFORMS, writing_packs.KIND_WORKFLOWS):
        pack = None
    else:
        pack = writing_packs.get_pack(kind, pack_id)
    if pack is None:
        return {"pack": None}
    return {"pack": pack}
