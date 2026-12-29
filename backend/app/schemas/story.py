"""故事 / 卷 schema。"""
from __future__ import annotations

import datetime

from pydantic import BaseModel, Field


class StoryCreate(BaseModel):
    title: str = Field(default="未命名故事", max_length=120)
    description: str = ""
    length_type: str | None = "long"
    perspective: str | None = "third"
    audience: str | None = "all"
    genre: str | None = ""
    # plots 有两种合法形态（2026-09-22 修）：大纲树结构化节点
    # （{id,text,order,parentId}，新建向导提交的就是这种）或裸字符串。
    # 此前只声明 list[str] → 向导提交结构化对象时 422、UI 只弹「创建失败」，
    # 表现为「点『创建并开始写作』没反应」，从 UI 建书整条路径走不通。
    plots: list[str | dict] = Field(default_factory=list)
    moods: list[str] = Field(default_factory=list)
    era: str | None = ""
    # 建书访谈攒的故事圣经（主角/动机/核心冲突/开场钩子）
    bible: dict | None = None
    # 纯手写空书：暂缓建书期后台规划，写满前 3~5 章后再通过读后访谈定纲
    defer_planning: bool = False


class StoryUpdate(BaseModel):
    title: str | None = Field(default=None, max_length=120)
    description: str | None = None
    length_type: str | None = None
    perspective: str | None = None
    audience: str | None = None
    genre: str | None = None
    plots: list[str | dict] | None = None
    moods: list[str] | None = None
    era: str | None = None
    bible: dict | None = None


class ChapterWordCountIn(BaseModel):
    """每章目标字数（500-20000），写入故事圣经 word_count。"""

    word_count: int = Field(ge=500, le=20_000)


class ChapterStoryIn(BaseModel):
    """生成第N章「要讲什么故事」。force=True 时强制重新生成（跳过缓存）。"""

    chapter: int = Field(ge=1)
    force: bool = False


class ChapterStorySaveIn(BaseModel):
    """保存作者编辑的单章故事。"""

    chapter: int = Field(ge=1)
    story: str
    base_version: int | None = Field(default=None, ge=0)


class ChapterCardIn(BaseModel):
    """AI 生成或补全单章结构化设计卡（8 字段）。"""

    chapter: int = Field(ge=1)
    fill_missing_only: bool = True


class ChapterCardSaveIn(BaseModel):
    """保存作者编辑的单章结构化设计卡。"""

    chapter: int = Field(ge=1)
    card: dict
    base_version: int | None = Field(default=None, ge=0)


class StoryOut(BaseModel):
    """
    Story 输出 schema。
    has_character_profiles / has_ref_image / plots / moods 由 service 层注入，
    不再在这里做磁盘 IO。
    """

    id: int
    title: str
    description: str | None = ""
    cover_image: str | None = None
    ref_image: str | None = None
    has_character_profiles: bool = False
    has_ref_image: bool = False
    length_type: str | None = "long"
    perspective: str | None = "third"
    audience: str | None = "all"
    genre: str | None = ""
    plots: list[str] = Field(default_factory=list)
    moods: list[str] = Field(default_factory=list)
    era: str | None = ""
    bible: dict | None = None
    created_at: datetime.datetime

    model_config = {"from_attributes": True}


class VolumeCreate(BaseModel):
    title: str | None = None  # 留空 → 后端自动「第N卷」


class VolumeUpdate(BaseModel):
    title: str | None = None


class VolumeOut(BaseModel):
    id: int
    story_id: int
    volume_number: int
    title: str
    created_at: datetime.datetime

    model_config = {"from_attributes": True}


class VolumeReorderItem(BaseModel):
    id: int
    volume_number: int
