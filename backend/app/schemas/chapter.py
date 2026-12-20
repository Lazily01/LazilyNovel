"""章节 / 聊天消息 schema。"""
from __future__ import annotations

import datetime

from pydantic import BaseModel


class ChatMessageIn(BaseModel):
    content: str


class ChatMessageOut(BaseModel):
    id: int
    chapter_id: int
    role: str
    content: str
    created_at: datetime.datetime

    model_config = {"from_attributes": True}


class ChapterOut(BaseModel):
    """章节出参。

    刻意不含 messages / images 关系：章节列表每章懒加载这两个关系会产生
    2N+1 查询（MUST-3 修复）。前端（frontend/src/lib/api/chapters.ts 的
    Chapter 类型声明了 messages 但无任何消费点）与后端消费方都不读这两个
    字段；聊天记录走 /api/chapters/{id}/messages 专属接口，漫画图走
    /api/chapters/{id}/refs 专属接口。
    """

    id: int
    story_id: int
    volume_id: int | None = None
    chapter_number: int
    title: str | None = ""
    novel_content: str | None = None
    content_source: str | None = None
    asset_group_id: int | None = None
    word_count: int | None = None
    # 正文版本号：编辑器保存时把它当 base_version 回传，服务端据此判断手里那版是否已过期。
    content_version: int = 1
    created_at: datetime.datetime

    model_config = {"from_attributes": True}


class ChapterUpdate(BaseModel):
    title: str | None = None
    novel_content: str | None = None
    volume_id: int | None = None


class ChapterReorderItem(BaseModel):
    id: int
    # 可空：导入的小说章节不强制挂卷（volume_id=NULL），拖拽排序同样要能用。
    # 必填 int 会让导入书在 UI 拖拽排序必然 422（2026-09-27 地毯式搜查抓到）。
    volume_id: int | None
    chapter_number: int


class ChapterOrderOut(BaseModel):
    """重排后的顺序投影：只有前端合并顺序需要的三个字段。

    刻意不回整章：前端 handleReorderChapters 拿到结果后只把这几个字段盖回本地
    state，正文由本地保留；早先这里回整张章节表（含 novel_content），拖一次目录
    就要把全书正文重传一遍（最大一本 114KB），纯带宽浪费。
    """

    id: int
    volume_id: int | None = None
    chapter_number: int


class ChapterReplaceIn(BaseModel):
    """全书章节查找替换请求。

    q 作为字面字符串匹配（大小写不敏感），不做搜索的 AND 词拆分。
    mode: next=逐条替换第一处命中，all=一键全部替换。
    """

    q: str
    replacement: str
    mode: str = "all"
