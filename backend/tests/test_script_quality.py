"""剧本质量门单元测试（纯函数，无 DB 依赖）。"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.services.script_quality import validate_episode_text, validate_outline
from app.services.script_writer import (
    _append_episode_content,
    script_text_to_html,
    stream_script_episode,
)

# 许三观试跑产出的大纲（已通过 shuohao 原版 node 校验器）——作为移植版的黄金样例
XSGO_OUTLINE = Path(
    "/Users/lazily/Desktop/懒人写作/小说文章/65881-许三观卖血记/xsg-workdir/outline.json"
)


def test_port_accepts_golden_outline():
    """移植版质量门必须接受原版 node 校验通过的大纲。"""
    if not XSGO_OUTLINE.exists():
        return  # 素材不在时跳过，不阻塞 CI
    outline = json.loads(XSGO_OUTLINE.read_text(encoding="utf-8"))
    report = validate_outline(outline)
    assert report["passed"], [v for v in report["violations"]]


def test_beat_gap_violation():
    outline = {
        "params": {"episodes": 10, "minutesPerEpisode": 3, "genre": "男频逆袭", "adaptMode": "原创"},
        "adaptation": {"core": "一个少年逆袭"},
        "characters": [
            {"id": "C01", "name": "林风", "tier": "lead", "role": "男主", "arc": "从废物到强者", "from": ["原创"]},
        ],
        "scenes": [{"id": "S01", "name": "林家老宅", "primary": True}],
        "beats": [
            {"id": "B01", "type": "打脸", "weight": "major", "episode": 1, "setup": "被辱", "payoff": "还手"},
            {"id": "B02", "type": "反转", "weight": "minor", "episode": 8, "setup": "布局", "payoff": "收割"},
        ],
        "episodes": [
            {"ep": i, "synopsis": "第%d集剧情" % i, "hook": "他能否翻盘？", "suspense": "背后黑手是谁",
             "sceneIds": ["S01"], "characterIds": ["C01"], "warnings": []}
            for i in range(1, 11)
        ],
    }
    report = validate_outline(outline)
    names = [g["name"] for g in report["violations"]]
    assert any("爽点间隔" in n for n in names), names


def test_dialogue_quote_violation():
    outline = {
        "params": {"episodes": 1, "minutesPerEpisode": 3, "genre": "家庭伦理", "adaptMode": "原创"},
        "adaptation": {"core": "父子和解"},
        "characters": [
            {"id": "C01", "name": "老周", "tier": "lead", "role": "父亲", "arc": "和解", "from": ["原创"]},
        ],
        "scenes": [{"id": "S01", "name": "周家院子", "primary": True}],
        "beats": [{"id": "B01", "type": "和解", "weight": "major", "episode": 1, "setup": "误会", "payoff": "解开"}],
        "episodes": [{
            "ep": 1,
            "synopsis": "老周说“我错了”",  # 引号对白，越界
            "hook": "父子能和解吗", "suspense": "真相是什么",
            "sceneIds": ["S01"], "characterIds": ["C01"], "warnings": [],
        }],
    }
    report = validate_outline(outline)
    assert not report["passed"]
    assert any("叙述体" in g["name"] for g in report["violations"])


def test_episode_text_duration_math():
    """时长引擎：45字台词=10秒(4.5字/秒)，动作节拍=2.5秒。12句×45字 + 24个动作 = 180秒。"""
    body = "一二三四五六七八九十" * 4 + "一二三四五"  # 45 字
    lines = [f"甲（平）：{body}" for _ in range(12)]
    actions = ["△一个动作节拍"] * 24
    beats: list[str] = []
    for i in range(24):
        beats.append(actions[i])
        if i < 12:
            beats.append(lines[i])
    text = "场 1 · 屋内 · 夜 · 内\n" + "\n".join(beats) + "\n"
    report = validate_episode_text(text, minutes_per_episode=3)
    assert report["seconds"] == 180.0
    assert report["in_range"]


def test_episode_text_gates():
    text = (
        "场 1 · 周家院子 · 傍晚 · 外\n"
        "△老周放下手里的活计，望向门口。\n"
        "老周（低沉）：回来啦。\n"
        "小周（别扭）：嗯。\n"
        "△父子隔着院子站着，谁也没先动。\n"
        "场 2 · 堂屋 · 夜 · 内\n"
        "△小周把一碗面推到老周面前。\n"
        "小周（轻）：趁热吃。\n"
    )
    report = validate_episode_text(text, minutes_per_episode=3)
    assert report["seconds"] > 0
    assert not report["overlong_lines"]
    assert report["hook_in_first_3_beats"]
    assert report["scenes_without_action"] == []
    # 短文本时长必然超容差，但其余门都应绿
    assert all(g["ok"] for g in report["gates"] if "时长" not in g["name"])


def test_episode_text_missing_action_beat():
    text = (
        "场 1 · 屋内 · 夜 · 内\n"
        "老周（叹）：这些年难为你了。\n"
        "小周（低）：别说了。\n"
        "场 2 · 屋外 · 夜 · 外\n"
        "小周（喊）：我去睡了。\n"
    )
    report = validate_episode_text(text, minutes_per_episode=3)
    assert report["scenes_without_action"] == [1, 2]


def test_episode_text_overlong_line():
    long_line = "老周（激动）：" + "你知不知道这些年我为你吃了多少苦受了多少罪流了多少眼泪熬了多少个不眠之夜呀"
    text = "场 1 · 屋内 · 夜 · 内\n△老周拍案而起。\n" + long_line + "\n"
    report = validate_episode_text(text, minutes_per_episode=3)
    assert report["overlong_lines"]


def test_unnamed_dialogue_is_not_silently_counted_as_zero_duration():
    text = "场 1 · 门口 · 夜 · 内\n苏念：先别开门。\n△苏念收好报告。\n“监控坏掉的时间，正好是案发那天。”"
    report = validate_episode_text(text, 3)
    assert report["unparsed_lines"] == ["“监控坏掉的时间，正好是案发那天。”"]
    assert not next(g for g in report["gates"] if g["name"] == "剧本节拍格式可识别")["ok"]


def test_script_html_preserves_one_beat_per_paragraph():
    html = script_text_to_html(
        "场 1 · 屋内 · 夜 · 内\n\n△ 老周拍案而起。\n老周（怒）：谁干的？"
    )
    assert html == (
        "<p>场 1 · 屋内 · 夜 · 内</p>"
        "<p>△ 老周拍案而起。</p>"
        "<p>老周（怒）：谁干的？</p>"
    )


@pytest.mark.asyncio
async def test_script_generation_disables_reasoning_and_guards_first_token(monkeypatch):
    captured = {}

    async def fake_stream(*_args, **kwargs):
        captured.update(kwargs)
        yield "场 1 · 屋内 · 夜 · 内"

    monkeypatch.setattr("app.services.script_writer.stream_with_system", fake_stream)
    outline = {
        "params": {"minutesPerEpisode": 3},
        "characters": [{"name": "老周", "role": "父亲", "tier": "lead"}],
        "scenes": [{"id": "S01", "name": "屋内"}],
        "beats": [],
        "episodes": [{
            "ep": 1, "synopsis": "老周等人", "hook": "谁来了", "suspense": "门外是谁",
            "sceneIds": ["S01"], "characterIds": ["C01"],
        }],
    }
    chunks = [chunk async for chunk in stream_script_episode(object(), outline, 1)]
    assert "".join(chunks).splitlines() == [f"场 {n} · 屋内 · 夜 · 内" for n in (1, 2, 3)]
    assert captured["disable_reasoning"] is True
    assert captured["first_token_timeout"] == 180


@pytest.mark.asyncio
async def test_short_script_only_inserts_beats_before_existing_ending(monkeypatch):
    from app.services import script_quality

    old = "\n".join([
        "场 1 · 屋内 · 夜 · 内",
        "△苏念推门。",
        "苏念：现在走。",
        "△门外传来脚步。",
        "苏念：谁在外面？",
    ])

    async def fake_complete(*_args, **_kwargs):
        return (
            "△苏念检查门锁，确认插销已经扣死。\n"
            "苏念：先别出声，门外的人不止一个。\n"
            "△灯突然灭了，走廊里传来一声轻响。"
        )

    monkeypatch.setattr("app.services.script_writer.complete_chat", fake_complete)
    monkeypatch.setattr(
        script_quality,
        "validate_episode_text",
        lambda *_args, **_kwargs: {
            "gates": [{"name": "时长 2.0 分钟", "ok": False, "detail": "仍短"}],
            "seconds": 120.0,
            "budget": 180,
        },
    )
    outline = {
        "params": {"minutesPerEpisode": 3},
        "characters": [{"name": "苏念", "role": "法医", "tier": "lead"}],
        "scenes": [{"id": "S01", "name": "屋内"}],
        "beats": [],
        "episodes": [{"ep": 1, "synopsis": "短集", "sceneIds": ["S01"], "characterIds": ["C01"]}],
    }
    expanded, report = await _append_episode_content(
        object(),
        outline,
        1,
        old,
        anchors="",
        minutes=3,
        report={"gates": [{"name": "时长", "ok": False, "detail": "太短"}], "seconds": 80, "budget": 180},
    )
    assert "苏念检查门锁" in expanded
    assert expanded.endswith("△门外传来脚步。\n苏念：谁在外面？")
    assert report["seconds"] == 120.0


@pytest.mark.parametrize("minutes", [1, 2, 3, 5])
def test_prompt_duration_budget_uses_the_validator_formula(minutes):
    from app.services.script_quality import DURATION_PARAMS, duration_targets

    dialogue, actions = duration_targets(minutes * 60)
    seconds = dialogue / DURATION_PARAMS["chars_per_second"] + actions * DURATION_PARAMS["action_seconds"]
    assert abs(seconds - minutes * 60) < 0.2


def test_a_better_total_cannot_hide_a_previously_passing_gate_regression():
    from app.services.script_writer import _safe_improvement

    before = {"seconds": 100, "budget": 180, "gates": [
        {"name": "时长 1.67 分钟", "ok": False}, {"name": "开场", "ok": True},
    ]}
    after = {"seconds": 180, "budget": 180, "gates": [
        {"name": "时长 3.00 分钟", "ok": True}, {"name": "开场", "ok": False},
    ]}
    assert not _safe_improvement(before, after)


def test_episode_only_prompts_its_registered_participants():
    from app.services.script_writer import build_episode_prompt

    outline = {"params": {"minutesPerEpisode": 3}, "characters": [
        {"id": "a", "name": "苏念", "tier": "lead"},
        {"id": "b", "name": "程越", "tier": "support"},
        {"id": "c", "name": "江帆", "tier": "functional"},
    ], "episodes": [{"synopsis": "核验报告", "characterIds": ["a", "c"]}]}
    _, prompt = build_episode_prompt(outline, 1)
    assert "苏念" in prompt and "江帆" in prompt
    assert "程越" not in prompt


@pytest.mark.asyncio
async def test_failed_append_uses_the_only_repair_budget(monkeypatch):
    from app.services import script_quality, script_writer

    calls = []
    body = "".join(f"场 {i} · 屋内 · 夜 · 内\n苏念：别动报告。\n△苏念关门。\n" for i in range(1, 5))
    report = {"seconds": 70, "budget": 180, "gates": [{"name": "时长", "ok": False}]}

    async def stream(*_args, **_kwargs):
        calls.append("draft")
        yield body

    async def append(*_args, **_kwargs):
        calls.append("repair")
        return body, report

    async def revise(*_args, **_kwargs):
        raise AssertionError("已用一次补写预算，不得再整集重试")

    monkeypatch.setattr(script_writer, "stream_script_episode", stream)
    monkeypatch.setattr(script_writer, "_append_episode_content", append)
    monkeypatch.setattr(script_writer, "revise_episode_with_quality", revise)
    monkeypatch.setattr(script_quality, "validate_episode_text", lambda *_a, **_kw: report)
    result, actual, repaired = await script_writer.generate_episode_with_quality(
        object(), {"params": {"minutesPerEpisode": 3}}, 1,
    )
    assert calls == ["draft", "repair"]
    assert result.strip() == script_quality.polish_episode_beats(body).strip() and actual == report and not repaired


@pytest.mark.asyncio
async def test_script_patch_cannot_replace_the_existing_cliffhanger(monkeypatch):
    from app.services import script_writer

    old = "场 1 · 屋内 · 夜 · 内\n苏念：别动报告。\n△苏念关门。\n苏念：谁在门外？"

    async def complete(*_args, **_kwargs):
        return json.dumps({"replace": [{"id": 4, "text": "苏念：这是新的结尾。"}]}, ensure_ascii=False)

    monkeypatch.setattr(script_writer, "complete_chat", complete)
    body, report = await script_writer._patch_episode_content(object(), old, "修复问题", minutes=3)
    assert body == old
    assert report["repair"]["reason"] == "ending-changed"


@pytest.mark.asyncio
async def test_overlong_episode_never_spends_its_repair_on_append(monkeypatch):
    from app.services import script_writer

    body = "场 1 · 屋内 · 夜 · 内\n" + "苏念：先检查报告，再去仓库。\n△苏念翻开档案。\n" * 80
    calls = []

    async def stream(*_args, **_kwargs):
        calls.append("draft")
        yield body

    async def patch(_cfg, old_body, _detail, *, minutes, **_kwargs):
        calls.append("patch")
        return old_body, validate_episode_text(old_body, minutes)

    async def append(*_args, **_kwargs):
        raise AssertionError("超长剧本不得再补写")

    monkeypatch.setattr(script_writer, "stream_script_episode", stream)
    monkeypatch.setattr(script_writer, "_patch_episode_content", patch)
    monkeypatch.setattr(script_writer, "_append_episode_content", append)
    await script_writer.generate_episode_with_quality(object(), {"params": {"minutesPerEpisode": 3}}, 1)
    assert calls == ["draft", "patch"]


@pytest.mark.asyncio
async def test_middle_budget_handoffs_keep_the_final_cliffhanger_complete(monkeypatch):
    from app.services import script_writer

    requests = []

    async def stream(*_args, **kwargs):
        requests.append(kwargs)
        if len(requests) < 3:
            yield "场 1 · 屋内 · 夜 · 内\n" + "苏念：先核对档案，再检查这份物证。\n△苏念翻开档案。\n" * 100
        else:
            yield "苏念：门外是谁？\n△门缝下推进一张署名收据。"

    monkeypatch.setattr(script_writer, "stream_with_system", stream)
    outline = {"params": {"minutesPerEpisode": 3}, "episodes": [{"synopsis": "核验物证"}]}
    body = "".join([c async for c in script_writer.stream_script_episode(object(), outline, 1)]).strip()
    assert len(requests) == 3
    assert body.endswith("苏念：门外是谁？\n△门缝下推进一张署名收据。")
    assert body.count("苏念：先核对档案") < 40
    assert validate_episode_text(body, 3)["in_range"]


def test_scene_header_glued_to_dialogue_is_split():
    from app.services.script_quality import polish_episode_beats, split_beats

    raw = "场 1 · 婚礼宴会厅 · 傍晚 · 内沈知微（冷笑）：您让我交出股权书？\n△沈知微拍桌。"
    polished = polish_episode_beats(raw)
    lines = polished.splitlines()
    assert lines[0] == "场 1 · 婚礼宴会厅 · 傍晚 · 内"
    assert lines[1] == "沈知微（冷笑）：您让我交出股权书？"
    kinds = [k for k, _ in split_beats(polished)]
    assert kinds[:2] == ["scene", "line"]


def test_episode_handoff_locks_prior_supporting_cast_names():
    from app.services.script_writer import episode_handoff

    out = episode_handoff("林慧兰（哽咽）：那是沈家的案子。\n林慧兰放下钥匙。", {"characters": [{"name": "沈知微"}]})
    assert "人物姓名锁定" in out and "林慧兰" in out
