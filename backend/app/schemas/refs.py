"""参考图（封面 / 角色 / 故事 / 资产组）相关端点 schema。

refs.py + stories.py 上传图片用的是同一个 base64 image 输入。
"""
from __future__ import annotations

from pydantic import BaseModel, Field


class Base64ImageIn(BaseModel):
    """通用 base64 PNG 图像上传载荷。

    用于：
    - POST /api/stories/{id}/upload-cover
    - POST /api/stories/{id}/ref-images
    - POST /api/chapters/{id}/ref-images
    - POST /api/stories/{id}/asset-groups/{gid}/ref-images
    """

    # data URL 头会让长度膨胀；max=10MB 的 base64 ≈ 13.4MB，留 16MB 兜底
    image: str = Field(..., min_length=1, max_length=16 * 1024 * 1024)


class AssetGroupChapterBindIn(BaseModel):
    """PUT /api/chapters/{id}/asset-group：把章节绑到一个资产组（或解绑）。

    group_id 可以是 None / 0 / "" 表示解绑；否则必须是合法整数 id。
    用 int | None 让 FastAPI 自动校验。
    """

    group_id: int | None = None


class AssetGroupCreateIn(BaseModel):
    """POST /api/stories/{id}/asset-groups：新建资产组。

    name + characters 字段历史上由 story_service.parse_asset_group_name /
    parse_character_profile 解析，那两个解析器接受多种形态（字符串 / 列表 /
    {"text": ...}），这里也跟着保持灵活。
    """

    name: str | None = Field(None, max_length=200)
    characters: object | None = Field(None, description="可以是 string / list / dict，由 parse_character_profile 解析")


class AssetGroupUpdateIn(BaseModel):
    """PUT /api/stories/{id}/asset-groups/{gid}：更新资产组（增量）。"""

    name: str | None = Field(None, max_length=200)
    characters: object | None = Field(None, description="同 AssetGroupCreateIn")
