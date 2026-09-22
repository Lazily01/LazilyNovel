"""新建作品契约回归（2026-09-22，UI 点击测试发现）。

症状：点「创建并开始写作」没反应（只弹一句「创建失败」），后端日志是
POST /api/stories 422。根因：StoryCreate.plots 声明 list[str]，而新建向导
提交的是大纲树结构化节点 [{id,text,order,parentId}] → pydantic 报 string_type。
修法：plots 接受 list[str | dict]（两种形态都是合法的大纲输入）。
"""
from __future__ import annotations

from app.schemas.story import StoryCreate, StoryUpdate


def test_create_accepts_structured_plot_nodes():
    """向导提交的结构化 plots 必须通过校验（这就是 422 的根因）。"""
    payload = {
        "title": "契约验证",
        "genre": "悬疑",
        "era": "现代",
        "plots": [
            {"id": "n_tag0", "text": "犯罪", "order": 0, "parentId": None},
        ],
        "moods": ["烧脑"],
    }
    m = StoryCreate(**payload)
    assert m.plots and isinstance(m.plots[0], dict)


def test_create_still_accepts_plain_string_plots():
    """裸字符串形态（旧客户端/导入路径）继续可用。"""
    m = StoryCreate(title="旧形态", plots=["第一卷 起", "第二卷 承"])
    assert m.plots == ["第一卷 起", "第二卷 承"]


def test_update_accepts_both_shapes():
    assert StoryUpdate(plots=[{"id": "a", "text": "x"}]).plots
    assert StoryUpdate(plots=["x"]).plots == ["x"]
