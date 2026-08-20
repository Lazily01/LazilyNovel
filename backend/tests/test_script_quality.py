"""剧本质量门单元测试（纯函数，无 DB 依赖）。"""
from __future__ import annotations

import json
from pathlib import Path

from app.services import script_quality
from app.services.script_quality import validate_episode_text, validate_outline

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
