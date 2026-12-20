"""文风系统单一来源与提示词一致性回归（2026-12-14）。"""
from __future__ import annotations

import json

import pytest

from app.services import chapter_writer, narrative_rules
from app.services.deai_rules import STYLE_RULES_BASE
from app.services.style_examples import render_example_block
from app.services.style_families import family_for_pack, list_families
from app.services.writing_packs import get_pack, list_packs, refresh_constraint


def test_every_style_pack_resolves_declared_voice_family():
    packs = list_packs("styles")["styles"]
    assert len(packs) == 24
    family_ids = {f["id"] for f in list_families()}
    for pack in packs:
        declared = str(pack.get("voice_family") or "").strip()
        if not declared:
            continue
        assert declared in family_ids, (pack["id"], declared)
        fam = family_for_pack(pack["id"])
        assert fam and fam["id"] == declared, (pack["id"], declared, fam and fam["id"])


def test_family_for_pack_does_not_recurse_into_writing_packs():
    from app.services import style_families, writing_packs

    style_families._pack_voice_families.cache_clear()
    writing_packs._cached.cache_clear()
    fam = style_families.family_for_pack("tomato-fast")
    assert fam and fam["id"] == "hot-short-burst"
    info = writing_packs._cached.cache_info()
    assert info.hits == 0 and info.misses == 0


def test_style_examples_are_genre_filtered():
    # 悬疑/科幻现在有匹配题材的热爽短打范例；不再把都市打脸范例塞进去
    suspense = render_example_block("hot-short-burst", scene_hint="档案 悬疑 死亡记录", genre="悬疑")
    assert "【原文范例·档案悬疑" in suspense
    assert "餐桌" not in suspense and "董事长" not in suspense
    scifi = render_example_block("hot-short-burst", scene_hint="档案 科幻 广播塔", genre="科幻")
    assert "【原文范例·科幻末世" in scifi
    assert "餐桌" not in scifi
    # 没有匹配题材（如玄幻）宁可不给
    assert render_example_block("hot-short-burst", scene_hint="升级 战斗", genre="玄幻") == ""
    # 匹配的都市职场语境仍能注入
    urban = render_example_block("hot-short-burst", scene_hint="餐桌 冲突 嘲讽 对话", genre="都市")
    assert "【原文范例·" in urban
    # 真实 title+summary 通常不含 tags 词：题材过滤后仍须回退注入，不能静默无范例
    real_seed = "失忆的客人\n陈默来访，描述自己遗忘了一个重要人物，林晚决定触碰其记忆修复，通过碎片引出‘苏禾’，照片作为钩子出现"
    suspense_real = render_example_block("cold-restraint", scene_hint=real_seed, genre="悬疑")
    assert "【原文范例·" in suspense_real
    urban_real = render_example_block(
        "hot-short-burst", scene_hint="抖出来的假账\n赵子豪设酒局逼林夜挡酒羞辱；左手抖动触发扫描。", genre="都市",
    )
    assert "【原文范例·" in urban_real
    # 复合题材按 token 精确匹配：都市悬疑只命中悬疑范例，不注入都市打脸
    composite = render_example_block("hot-short-burst", scene_hint="档案 开篇", genre="都市悬疑")
    assert "档案悬疑" in composite
    assert "餐桌" not in composite and "董事长" not in composite
    # 未填题材时不注入带题材限制的范例（宁可不给）
    assert render_example_block("hot-short-burst", scene_hint="档案 开篇", genre="") == ""
    # 范例文件路径按本文件定位，所有条目必须真实存在
    from app.services import style_examples

    for entries in style_examples._load()["examples"].values():
        for item in entries:
            assert style_examples._example_path(item).is_file(), item.get("path")


def test_list_writing_packs_without_body_does_not_mutate_cache():
    from app.routers.writing_packs import list_writing_packs

    before = list(get_pack("styles", "tomato-fast")["instructions"])
    assert before
    data = list_writing_packs(kind="styles", form=None, with_body=False)
    assert all("instructions" not in pack for pack in data["styles"])
    after = get_pack("styles", "tomato-fast")
    assert after["instructions"] == before


def test_chunk_style_guidance_no_genre_hardcode():
    profiles = (
        ("番茄短篇·强钩子", "【声音家族：热爽短打（唯一数值口径）】avg_sentence_len=8-14, paragraph_len_median=16-28, short_para_ratio=0.5-0.7, dialogue_ratio=0.24-0.38, simile_per_1000=0-1.0"),
        ("冷峻克制", "【声音家族：冷峻克制（唯一数值口径）】avg_sentence_len=10-17, paragraph_len_median=35-65, short_para_ratio=0.18-0.38, dialogue_ratio=0.18-0.3"),
        ("古典雅致", "register=classical"),
    )
    guides = set()
    for genre in ("悬疑", "科幻", "玄幻", "都市"):
        guide = chapter_writer._chunk_style_guidance(
            literary=False, genre=genre, style_profile=profiles[0][1],
        )
        guides.add(guide)
    assert len(guides) == 1
    guide = next(iter(guides))
    assert "严格贴合前文指定的文风参数" in guide
    assert "本次写法硬指标" in guide
    assert "对话占比 24%-38%" in guide
    assert "段落中位 16-28 字" in guide
    for legacy in ("先立光线冷暖", "天地气机", "本段必须以定场氛围", "62%-78%", "实时算计"):
        assert legacy not in guide, legacy


def test_writer_and_beats_prompts_are_style_neutral():
    # 写手系统提示不再强制每章四层画面/定场顺序
    assert "必须扎实写出以下四层画面与张力" not in chapter_writer._WRITER_SYSTEM
    assert "按「定场氛围→人物立象/交锋→" not in chapter_writer._WRITER_SYSTEM
    # 节拍卡只锁事实，氛围/动作/心理字段可留空，且把开篇/配比交给文风
    assert "可留空" in chapter_writer._BEATS_SYSTEM
    assert "开篇方式、对话配比与描写重心由作者选中的文风决定" in chapter_writer._BEATS_SYSTEM
    # 基础底线把具体配比让位给文风包，只保留跨文风 AI 指纹
    assert "一律以用户选中的文风要求为准" in STYLE_RULES_BASE
    assert "未指定文风时才用默认节奏" in STYLE_RULES_BASE
    assert "人味零件" not in STYLE_RULES_BASE
    assert "28%-38%" not in STYLE_RULES_BASE
    # L0 不再写死比喻/身体反应数量，同一指标只由 voice_vector 决定
    assert "全章至多 2 处" not in STYLE_RULES_BASE
    assert "全章身体反应≤1-2 处" not in STYLE_RULES_BASE
    # 人物外貌改为首次出场一句可区分特征，不再强制成段外貌
    assert "新角色第一次出场时" in narrative_rules.NARRATIVE_RULES
    assert "一句带过、不必成段" in narrative_rules.NARRATIVE_RULES


def test_refresh_constraint_picks_up_current_style_pack():
    old = json.dumps({
        "tone": "番茄快节奏",
        "style_pack_id": "tomato-fast",
        "platform_pack_id": "tomato",
        "rules": ["旧版规则：对话 35-55%"],
        "params": {"dialogue_ratio": [0.35, 0.55]},
        "style_profile": {"recipe": "保留作者样章配方"},
        "tuning_rules": ["保留手感"],
    }, ensure_ascii=False)
    refreshed = json.loads(refresh_constraint(old))
    pack = get_pack("styles", "tomato-fast")
    assert refreshed["rules"] == pack["instructions"]
    assert refreshed["params"] == pack["params"]
    assert refreshed["style_profile"] == {"recipe": "保留作者样章配方"}
    assert refreshed["tuning_rules"] == ["保留手感"]
    assert refreshed["schema_version"] == 1
    assert refreshed["voice_vector"]


def test_refresh_constraint_rejects_unresolvable_pack():
    old = json.dumps({
        "tone": "已删除的风格",
        "style_pack_id": "gone-pack",
        "rules": ["旧规则"],
        "params": {},
    }, ensure_ascii=False)
    assert refresh_constraint(old) is None
    assert refresh_constraint("{bad json") is None


def test_constraint_schema_roundtrip_and_voice_vector_snapshot(monkeypatch):
    from app.services import style_families
    from app.services.conversation_tools.writing._context import _pack_constraint_block
    from app.services.style_constraint_schema import (
        constraint_schema_version,
        dump_constraint,
        parse_constraint,
    )

    from app.services.writing_packs import build_constraint

    built = build_constraint(style_pack_id="tomato-fast")
    assert built["schema_version"] == 1
    assert built["voice_vector"]["paragraph_len_median"] == [16, 28]
    raw = dump_constraint(built)
    parsed = parse_constraint(raw)
    assert parsed["voice_vector"] == built["voice_vector"]
    assert constraint_schema_version(raw) == 1
    assert parse_constraint("{bad") == {}

    original = style_families._load()
    changed = {
        "families": [
            {
                **family,
                "voice_vector": {
                    **family["voice_vector"],
                    "paragraph_len_median": [99, 111],
                },
            } if family["id"] == "hot-short-burst" else family
            for family in original["families"]
        ]
    }
    monkeypatch.setattr(style_families, "_load", lambda: changed)
    # 有快照：家族数据更新不影响老作品
    snapshot_vec = style_families.resolve_voice_vector(
        "tomato-fast", built["params"], built["voice_vector"],
    )
    assert snapshot_vec["paragraph_len_median"] == [16, 28]
    block = _pack_constraint_block(built)
    assert "paragraph_len_median=16-28" in block
    # 没有快照的旧约束仍读实时家族
    live = style_families.resolve_voice_vector("tomato-fast")
    assert live["paragraph_len_median"] == [99, 111]


def test_resolve_voice_vector_is_single_source():
    from app.services.conversation_tools.writing._context import _pack_constraint_block
    from app.services.style_families import resolve_voice_vector

    # tomato-fast: pack params 0.22-0.38 覆盖家族 0.28-0.40
    assert resolve_voice_vector("tomato-fast")["dialogue_ratio"] == [0.22, 0.38]
    # tomato-short-hook: 当前包 params 显式 0.24-0.38，且能解析到 hot-short-burst 家族
    short_vec = resolve_voice_vector("tomato-short-hook")
    assert short_vec["dialogue_ratio"] == [0.24, 0.38]
    assert "avg_sentence_len" in short_vec

    block = _pack_constraint_block({
        "style_pack_id": "tomato-fast",
        "tone": "番茄快节奏",
        "rules": ["规则"],
        "params": {"dialogue_ratio": [0.22, 0.38], "opening_type": "conflict_dialogue"},
    })
    assert block.count("dialogue_ratio=") == 1
    assert "唯一数值口径" in block
    assert "opening_type=conflict_dialogue" in block


def test_resolved_voice_vector_is_used_by_scoring_and_contract():
    from app.services.chapter_contract import build_chapter_contract
    from app.services.quality_scoring import score_text

    # score_text 必须用包 params 覆盖后的对话区间（tomato-fast=22-38，而非家族 32-50）
    scored = score_text("他推开门，屋里没人。", style_pack_id="tomato-fast")
    by_key = {row["key"]: row for row in scored["checks"]}
    assert by_key["dialogue_pct"]["target"] == "22-38%"
    script_scored = score_text("他推开门，屋里没人。", style_pack_id="script-strong")
    assert {row["key"]: row for row in script_scored["checks"]}["dialogue_pct"]["target"] == "80-100%"

    # 没有 params.dialogue_ratio 的包（suspense-mystery）也要从家族向量得到契约项
    class _S:
        perspective = "第三人称"

    story = _S()
    story.style_constraint = json.dumps({
        "tone": "悬疑·灵异推理",
        "style_pack_id": "suspense-mystery",
        "params": {},
    }, ensure_ascii=False)
    contract = build_chapter_contract(
        story_id=1, chapter_number=1, bp={}, bible={}, story=story, target_words=2000,
    )
    item = contract.by_id("style_dialogue_ratio")
    assert item is not None
    assert item.params == {"lo": 0.18, "hi": 0.3}


def test_no_pack_instruction_conflicts_with_resolved_dialogue_range():
    import re

    from app.services.style_families import resolve_voice_vector

    for pack in list_packs("styles")["styles"]:
        family = family_for_pack(pack["id"])
        if not family:
            continue
        vector = resolve_voice_vector(pack["id"])
        lo, hi = vector["dialogue_ratio"][0] * 100, vector["dialogue_ratio"][1] * 100
        for line in pack.get("instructions") or []:
            for match in re.finditer(r"对话占\s*(\d+)%\s*[-~]\s*(\d+)%", line):
                assert abs(int(match.group(1)) - lo) < 0.5, (pack["id"], line)
                assert abs(int(match.group(2)) - hi) < 0.5, (pack["id"], line)


def test_postprocess_no_longer_force_splits_normal_paragraphs():
    from app.services.chapter_postprocess import _normalize_once

    body = (
        "第一段三十字左右的正常叙述，包含一个完整的动作和一处环境细节，不需要改动。\n\n"
        "第二段同样长度正常，也不需要被强制切碎成手机短段，保持原样。"
    )
    fixed, counts = _normalize_once(body, quote_prefer_corner=None)
    assert "mobile" not in counts
    assert fixed == body


def test_author_sample_excerpt_is_injected_as_few_shot():
    from app.services.conversation_tools.writing._context import _style_sources

    constraint = {
        "tone": "我的文风",
        "style_pack_id": "tomato-fast",
        "rules": ["规则"],
        "params": {},
        "sample_excerpt": "他把杯子放下，指腹在桌沿蹭了一下。" * 8,
    }
    _, profile = _style_sources(constraint, "", scene_hint="正文", genre="都市")
    assert "【作者样章原文" in profile
    assert "把杯子放下" in profile
    # 有作者样章时优先用原文做 few-shot，不再塞内置范例
    assert "【原文范例" not in profile


@pytest.mark.asyncio
async def test_extract_style_keeps_sample_excerpt(monkeypatch):
    from app.services import style_service

    async def fake_complete(**kwargs):
        return '{"tone":"冷峻","pacing":"快","taboos":[]}'

    monkeypatch.setattr(style_service, "complete_chat", fake_complete)
    result = await style_service.extract_style_constraint("原文样章" * 200, object())
    assert result["tone"] == "冷峻"
    assert result["sample_excerpt"].startswith("原文样章")
    assert len(result["sample_excerpt"]) <= 1200


def test_simile_density_enters_quality_items_and_slop():
    from app.services.chapter_quality import check_chapter_quality_items
    from app.services.chapter_quality_controller import ChapterQualitySnapshot, objective_slop_items

    text = "他走过去。\n\n" + "她像一阵风，又像一场雨，还像一道光。" * 4
    metrics, items = check_chapter_quality_items(text)
    assert any(item.code == "simile" for item in items)
    snapshot = ChapterQualitySnapshot(text=text, items=tuple(items), metrics=metrics)
    assert "simile" in {item.code for item in objective_slop_items(snapshot)}


def test_cross_chapter_repeat_detection():
    from app.services.quality_metrics import cross_chapter_repeats

    previous = "她慢慢合上抽屉。“我不确定，”她低声说，“我还能找多久。”\n\n诊室安静下来，灯管嗡鸣。"
    current = "走廊的灯灭了。\n\n“我不确定，”她低声说，“我还能找多久。”\n\n她转身离开，脚步声消失。"
    repeats = cross_chapter_repeats(current, [previous])
    assert len(repeats) == 1
    assert "我还能找多久" in repeats[0]
    assert cross_chapter_repeats("全新的一句完整话语，没有重复。", [previous]) == []

    # 换人名/连接词的近似复用也要抓到（真实 4 章样本 ch2「她低声说」→ ch3「林晚低声说」）
    variant = "“我不确定，”林晚低声说，“我还能找多久。”"
    assert any("我还能找多久" in s for s in cross_chapter_repeats(variant, [previous]))
    # 跨章复用的标志比喻片段也要抓到
    prev2 = "他说到一半就停住了，像一个人踩在薄冰上，不敢用力。"
    cur2 = "她想起那句话的尾巴，像一个人踩在薄冰上，不敢用力。"
    assert any("薄冰" in s for s in cross_chapter_repeats(cur2, [prev2]))


def test_cross_chapter_guard_in_prompts():
    assert "跨章不复用" in chapter_writer._WRITER_SYSTEM
    assert "上一章没有的新信息" in chapter_writer._BEATS_SYSTEM


def test_cross_chapter_repeat_stays_in_both_snapshots_for_repair_judging():
    """跨章重复项必须同时进入 before/after，否则同文候选会被误判成 style-polish-improved。"""
    from app.services.chapter_quality_controller import (
        QualityPolicy,
        evaluate_chapter_quality_with_continuity,
        judge_style_polish,
    )

    previous = "她慢慢合上抽屉。“我不确定，”她低声说，“我还能找多久。”\n\n诊室安静下来，灯管嗡鸣。"
    draft = "走廊的灯灭了。\n\n“我不确定，”她低声说，“我还能找多久。”\n\n她转身离开，脚步声消失。"
    before, repeats = evaluate_chapter_quality_with_continuity(
        draft, contract=None, hero="", previous_texts=[previous],
    )
    assert repeats
    assert "cross_chapter_repeat" in {item.code for item in before.items}
    # 候选稿即使文本没变，也必须带着同一项重新评估，不能被当成“问题已消失”
    candidate, _ = evaluate_chapter_quality_with_continuity(
        draft, contract=None, hero="", previous_texts=[previous],
    )
    decision = judge_style_polish(before, candidate, target_words=None, policy=QualityPolicy.auto_chapter())
    assert decision.accepted is False

    cleaned = "走廊的灯灭了。\n\n她没有回头。\n\n她转身离开，脚步声消失。"
    after, repeats_after = evaluate_chapter_quality_with_continuity(
        cleaned, contract=None, hero="", previous_texts=[previous],
    )
    assert repeats_after == []
    assert "cross_chapter_repeat" not in {item.code for item in after.items}


def test_cross_chapter_repeat_items_keep_count_for_acceptance():
    from app.services.chapter_quality_controller import evaluate_chapter_quality_with_continuity

    previous = "第一句重复的前文完整句子写在这里。\n\n第二句重复的前文完整句子也在这里。"
    draft = "第一句重复的前文完整句子写在这里。\n\n第二句重复的前文完整句子也在这里。"
    snapshot, repeats = evaluate_chapter_quality_with_continuity(
        draft, contract=None, hero="", previous_texts=[previous],
    )
    assert len(repeats) == 2
    assert [item.code for item in snapshot.items].count("cross_chapter_repeat") == 2


def test_beat_hook_reaches_contract_and_canon_role_reaches_writer_checklist():
    from app.services.chapter_contract import build_chapter_contract, render_for_writer
    from app.services.chapter_writer import _render_beats

    beats = _render_beats({"ending_hook": "他发现照片背面写着明天的日期"})
    class _Story:
        perspective = "第三人称"
        style_constraint = None
    bp = {
        "premise": "姐姐林岚推开房门，发现桌上有一张旧照片。",
        "characters_state": [{"name": "陈默"}],
    }
    contract = build_chapter_contract(
        story_id=1, chapter_number=1, bp=bp, bible={"protagonist": {"name": "陈默"}},
        story=_Story(), target_words=2000, beats_text=beats,
    )
    hook = contract.by_id("hook")
    assert hook is not None
    assert "明天的日期" in hook.requirement
    assert any(item.check == "role_name_present" for item in contract.items)
    assert "林岚" in render_for_writer(contract)
