"""AI 端点请求 schema。

把过去散在路由里的 await request.json() + body.get(...) 改造为类型化输入：
- OpenAPI 文档自动暴露字段、类型、上限
- 缺字段 / 类型错 / 长度溢出 → FastAPI 自动返回 422，不再走业务代码
- 前端可由 OpenAPI 自动生成 client，类型契约不丢
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class AIAssistIn(BaseModel):
    """POST /api/ai/assist：选区一次性变换（扩写/缩写/润色/重写）。"""

    action: Literal["continue", "longer", "shorter", "polish", "rewrite"] = Field(
        ..., description="动作类型；continue=续写正文（不需要选区）",
    )
    text: str = Field("", max_length=20000, description="选中文字（continue 时可空）")
    context: str = Field("", max_length=50000, description="正文上下文，给 AI 看的背景")


class AIInlineCompleteIn(BaseModel):
    """POST /api/ai/inline-complete：编辑器内联补全（"幽灵字"提示）。"""

    before: str = Field("", max_length=10000, description="光标之前的正文")
    after: str = Field("", max_length=10000, description="光标之后的正文")


class RegenerateImageIn(BaseModel):
    """POST /api/chapters/{id}/regenerate-image/{n}：用新 prompt 重生单张图。"""

    prompt: str = Field(..., min_length=1, max_length=4000, description="本张分镜的新 prompt")


class ImageCountIn(BaseModel):
    """PUT /api/chapters/{id}/image-count：设置该章节漫画分镜张数。"""

    image_count: int = Field(..., description="必须在 ALLOWED_IMAGE_COUNTS = [4,6,8,10,12,15,20] 内")


class ColorModeIn(BaseModel):
    """PUT /api/chapters/{id}/color-mode：黑白/彩色切换。"""

    color_mode: Literal["bw", "color"] = "bw"


class ChapterContentIn(BaseModel):
    """PUT /api/chapters/{id}/content：保存章节正文 + 可选标题。"""

    novel_content: str = Field(..., max_length=10_000_000, description="HTML 正文，支持 ProseMirror 富文本")
    title: str | None = Field(None, max_length=200, description="章节标题；可选")


class ImportNovelToChapterIn(BaseModel):
    """POST /api/chapters/{id}/import-novel：把一段文本作为章节正文导入。

    注意：上限来自 settings.max_imported_novel_chars（默认 500 万），运行时由路由层
    再校验 PayloadTooLarge；schema 这里给一个静态硬上限避免恶意超大请求把进程内存打爆。
    """

    content: str = Field(..., min_length=1, max_length=20_000_000)


class MangaScenesIn(BaseModel):
    """POST /api/chapters/{id}/scenes：直接保存分镜列表（手动改稿用）。

    不在 schema 强制 list 长度，因为 image_count 是动态的（4-20）；运行时由路由层
    校验 len(scenes) == _effective_image_count(chapter)。
    """

    scenes: list[str] = Field(..., min_length=1, max_length=64)


class CharacterProfilesFreeFormIn(BaseModel):
    """PUT /api/chapters/{id}/characters 与 PUT /api/stories/{id}/characters。

    历史上接受多种形态（string / list / dict / { "characters": [...] }），由
    story_service.parse_character_profile 解析。这里给一个 typed 入口但允许任意结构，
    用 model_extra=allow 兜住未声明字段。
    """

    # 显式列两个最常见字段；其它任意字段由 model_config 的 extra=allow 容纳
    characters: object | None = None
    text: str | None = Field(None, max_length=200_000)

    model_config = {"extra": "allow"}
