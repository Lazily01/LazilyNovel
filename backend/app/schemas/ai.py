"""AI 端点请求 schema。

把过去散在路由里的 await request.json() + body.get(...) 改造为类型化输入：
- OpenAPI 文档自动暴露字段、类型、上限
- 缺字段 / 类型错 / 长度溢出 → FastAPI 自动返回 422，不再走业务代码
- 前端可由 OpenAPI 自动生成 client，类型契约不丢
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator


class AIAssistIn(BaseModel):
    """POST /api/ai/assist：选区一次性变换（扩写/缩写/润色/重写）。"""

    action: Literal["continue", "longer", "shorter", "polish", "rewrite"] = Field(
        ..., description="动作类型；continue=续写正文（不需要选区）",
    )
    text: str = Field("", max_length=20000, description="选中文字（continue 时可空）")
    context: str = Field("", max_length=50000, description="正文上下文，给 AI 看的背景")
    story_id: int | None = Field(None, description="关联作品 ID，用于注入文风约束")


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
    base_version: int | None = Field(
        None,
        ge=0,
        description=(
            "客户端读到的正文版本（ChapterOut.content_version）。不匹配回 409，一个字都不写；"
            "普通保存必须提供。迁移/内部脚本显式 force_unversioned=true 才允许无条件覆盖。"
        ),
    )
    force_unversioned: bool = Field(
        False,
        description="仅迁移/内部脚本使用：跳过版本锁。UI 不得使用；正文写入仍会做快照。",
    )
    allow_blank: bool = Field(
        False,
        description=(
            "显式允许把已有正文清空。缺省 False：章节当前有正文、而本次提交的正文为空时回 400，"
            "不静默清空（清空是正文丢失，且不总是有版本可回滚）。"
            "确实要清空的调用方（实验设施/脚本）显式传 true。"
        ),
    )

    @field_validator("novel_content", "title")
    @classmethod
    def _strip_nul(cls, v: str | None) -> str | None:
        # Postgres 的 text 拒绝 \x00，漏一个就是 500。正文/标题里的 NUL 只可能是
        # 剪贴板或二进制污染，对文本没有意义，直接剥掉（2026-09-25 极端测试抓到）。
        if isinstance(v, str) and "\x00" in v:
            return v.replace("\x00", "")
        return v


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


class AIChatMessage(BaseModel):
    """对话历史里的一条消息。"""

    role: Literal["user", "assistant"]
    content: str = Field(..., max_length=20_000)


class AIChatIn(BaseModel):
    """POST /api/ai/chat：通用多轮对话（写作页右侧 AI 对话 Tab 用）。

    与 /api/ai/assist（一次性文本变换）的区别：
    - assist 是"把这段文字润色/扩写/重写"，输入输出都是文本片段
    - chat 是"和 AI 多轮对话"，输入是 messages 历史，输出是 AI 的自然语言回复

    所以 chat 不会出现"AI 把用户输入原样吐回来"的问题（那是 assist 的 polish
    action 把用户输入当"待润色文本"导致的）。
    """

    messages: list[AIChatMessage] = Field(..., min_length=1, max_length=50)
    """可选：当前章节正文，作为对话的背景上下文（让 AI 回答更贴合作者正在写的内容）"""
    chapter_context: str = Field("", max_length=8000)
    """可选：选区引用片段（用户从正文选中文字点"询问"送来的）"""
    quote: str = Field("", max_length=4000)
    story_id: int | None = Field(None, description="关联作品 ID，用于注入文风约束")
