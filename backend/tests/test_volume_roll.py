"""volume_roll 单元测试：卷末检测 / 大纲回填 / 生成解析（不调 LLM、不写库）。"""
import asyncio
import json

import pytest

from app.services.volume_roll import (
    _num,
    apply_volume_outline,
    detect_volume_end,
    generate_volume_beats,
    generate_volume_outline,
)

PLOTS = [
    {"id": "n_v1", "text": "第一卷 裁员反杀（第1-130章）", "order": 0, "parentId": None},
    {"id": "n_v1_c1", "text": "第1章 裁员现场：千页合同砸回去", "order": 0, "parentId": "n_v1"},
    {"id": "n_v2", "text": "第二卷 财阀跪审（第131-250章）", "order": 1, "parentId": None},
    {"id": "n_v2_c131", "text": "第131章 天价委托上门", "order": 0, "parentId": "n_v2"},
]


class _FakeCfg:
    pass


class _MockComplete:
    """monkeypatch complete_chat 的钩子：返回预设内容。"""

    def __init__(self, resp: str):
        self.resp = resp
        self.calls = []

    async def __call__(self, messages, cfg, **kwargs):
        self.calls.append(messages)
        return self.resp


@pytest.mark.parametrize(
    "ch,expected",
    [
        (130, ("n_v1", "第一卷 裁员反杀（第1-130章）", 1)),
        (250, ("n_v2", "第二卷 财阀跪审（第131-250章）", 2)),
        (131, None),
        (1, None),
    ],
)
def test_detect_volume_end(ch, expected):
    assert detect_volume_end(PLOTS, ch) == expected


def test_detect_volume_end_fallback_max_chapter():
    # 卷文本无括号范围时，回退取该卷下最大章号
    plots = [
        {"id": "v1", "text": "第一卷", "order": 0, "parentId": None},
        {"id": "v1c5", "text": "第5章 甲", "order": 0, "parentId": "v1"},
        {"id": "v1c9", "text": "第9章 乙", "order": 1, "parentId": "v1"},
    ]
    assert detect_volume_end(plots, 9) == ("v1", "第一卷", 1)
    assert detect_volume_end(plots, 5) is None


def test_num_cn_to_int():
    assert _num("一") == 1
    assert _num("十") == 10
    assert _num("十二") == 12
    assert _num("二十一") == 21
    assert _num("3") == 3


def test_apply_volume_outline_replaces_children_only():
    chs = [
        {"n": 131, "name": "天价委托上门", "summary": "财阀递来百亿对赌"},
        {"n": 132, "name": "条款里的暗门", "summary": "陆沉发现午夜标记"},
    ]
    out = apply_volume_outline(PLOTS, 2, "n_v2", chs)
    # 第一卷节点与子章保留
    assert any(n["id"] == "n_v1" and n.get("parentId") is None for n in out)
    assert any(n["id"] == "n_v1_c1" for n in out)
    # 第二卷旧子章（n_v2_c131 旧文）被替换为新内容，且只有新两章
    v2_children = [n for n in out if n.get("parentId") == "n_v2"]
    assert len(v2_children) == 2
    assert v2_children[0]["id"] == "n_v2_c131"
    assert "天价委托上门" in v2_children[0]["text"]


def test_apply_volume_outline_text_format():
    chs = [{"n": 131, "name": "天价委托上门", "summary": "财阀递来百亿对赌"}]
    out = apply_volume_outline(PLOTS, 2, "n_v2", chs)
    node = next(n for n in out if n["id"] == "n_v2_c131")
    assert node["text"] == "第131章 天价委托上门：财阀递来百亿对赌"


@pytest.mark.asyncio
async def test_generate_volume_outline_ok(monkeypatch):
    payload = {
        "chapters": [
            {"n": 131, "name": "天价委托上门", "summary": "财阀递来百亿对赌"},
            {"n": 132, "name": "条款里的暗门", "summary": "发现午夜标记"},
        ]
    }
    mock = _MockComplete("前言\n" + json.dumps(payload, ensure_ascii=False) + "\n后语")
    monkeypatch.setattr("app.services.text_model.complete_chat", mock)
    res = await generate_volume_outline(
        _FakeCfg(),
        vol_label="第二卷",
        vol_text="第二卷 财阀跪审（第131-250章）",
        start=131,
        end=132,
        existing="（无）",
        foreshadowing="- 旧戒指痕（未回收，本卷应推进）",
    )
    assert res == payload["chapters"]
    # 上下文必须含伏笔纪律信息
    system = mock.calls[0][0]["content"]
    assert "未回收" in system and "伏笔" in system


@pytest.mark.asyncio
async def test_generate_volume_outline_bad_json_returns_none(monkeypatch):
    mock = _MockComplete("这根本不是JSON")
    monkeypatch.setattr("app.services.text_model.complete_chat", mock)
    res = await generate_volume_outline(
        _FakeCfg(),
        vol_label="第二卷",
        vol_text="第二卷",
        start=131,
        end=250,
        existing="",
        foreshadowing="",
    )
    assert res is None


@pytest.mark.asyncio
async def test_generate_volume_outline_missing_chapters_returns_none(monkeypatch):
    payload = {"chapters": [{"n": 131, "name": "a", "summary": "b"}]}
    mock = _MockComplete(json.dumps(payload))
    monkeypatch.setattr("app.services.text_model.complete_chat", mock)
    res = await generate_volume_outline(
        _FakeCfg(),
        vol_label="第二卷",
        vol_text="第二卷",
        start=131,
        end=250,
        existing="",
        foreshadowing="",
    )
    assert res is None


@pytest.mark.asyncio
async def test_generate_volume_beats_ok(monkeypatch):
    md = "## 第二卷\n- 卷目标：…\n### 节拍表\n| … |"
    mock = _MockComplete(md)
    monkeypatch.setattr("app.services.text_model.complete_chat", mock)
    res = await generate_volume_beats(
        _FakeCfg(),
        title="测试书",
        bible_text="开篇：…",
        vol_label="第二卷",
        vol_scope="（第131章起）",
        prev_count=1,
        outline_section="- 第131章 天价委托",
        prev_beats_tail="…",
        progress_tail="…",
        foreshadowing="- 旧戒指痕【本卷应推进】",
    )
    assert res == md
    system = mock.calls[0][0]["content"]
    assert "伏笔纪律" in system
