"""story_bootstrap 统一建书管线的纯函数单测（适配层：文本 → outline_vols / bible）。

背景：市场扫榜旧直建书入口改走统一管线后，候选文本通过
outline_volumes_from_text / bible_from_candidate 适配成结构化参数。
这里锁住解析行为（含脏格式容错），防止建书入口静默劣化。
"""
from __future__ import annotations


def test_outline_volumes_from_text_basic():
    from app.services.story_bootstrap import outline_volumes_from_text

    text = "前 3 章大纲：\n第1章：雨夜退婚\n第2章：金手指觉醒\n第3章：第一次打脸"
    vols = outline_volumes_from_text(text)
    assert len(vols) == 1
    assert vols[0]["volume"] == "第一卷"
    chapters = vols[0]["chapters"]
    assert [c["name"] for c in chapters] == ["第1章", "第2章", "第3章"]
    assert chapters[0]["summary"] == "雨夜退婚"


def test_outline_volumes_from_text_chinese_numerals_and_empty():
    from app.services.story_bootstrap import outline_volumes_from_text

    vols = outline_volumes_from_text("第十二章：大结局\n")
    assert vols[0]["chapters"][0]["name"] == "第十二章"
    # 无章行 → 空列表（调用方据此 BadRequest）
    assert outline_volumes_from_text("随便写点什么，没有章行") == []
    assert outline_volumes_from_text("") == []
    assert outline_volumes_from_text(None) == []


def test_bible_from_candidate_full():
    from app.services.story_bootstrap import bible_from_candidate

    desc = "雨夜退婚，他觉醒了。\n\n主角反差：落魄赘婿实为隐藏宗师\n金手指：能看见万物寿命\n关键人物：冷面女总裁林晚"
    bible = bible_from_candidate(desc)
    assert bible["core_conflict"].startswith("雨夜退婚")
    assert bible["golden_finger"] == "能看见万物寿命"
    assert bible["protagonist"]["personality"] == "落魄赘婿实为隐藏宗师"
    assert bible["supporting_cast"][0]["name"] == "冷面女总裁林晚"


def test_bible_from_candidate_minimal_and_empty():
    from app.services.story_bootstrap import bible_from_candidate

    # 只有钩子一行：core_conflict 有值，其余键缺失（下游必须容忍）
    bible = bible_from_candidate("只有一句话的钩子")
    assert bible == {"core_conflict": "只有一句话的钩子"}

    # 全空输入：不抛错，给占位冲突（后台蓝图补全会接管）
    empty = bible_from_candidate("")
    assert empty["core_conflict"] == "（待补全）"


def test_bible_core_conflict_truncated():
    from app.services.story_bootstrap import bible_from_candidate

    bible = bible_from_candidate("长" * 500)
    assert len(bible["core_conflict"]) == 200
