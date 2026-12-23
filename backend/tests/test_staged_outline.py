"""分阶段建书流水线单元测试（覆盖合并契约、自检纠偏、出场纪律与纯文学漂移检查）。"""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from app.services import staged_outline as so


def _stage_outputs():
    s1 = {
        "title": "我靠手抖成了首富",
        "platform": "起点、掌阅（付费订阅）",
        "style_note": "口语对话推进，短段干脆，少装饰比喻",
        "premise": "保安林夜发现手抖能看穿数字谎言。",
        "core_experience": "拆穿假账带来的爽感",
        "golden_finger": "手抖看穿数字谎言，每天3次",
        "core_conflict": "林夜vs物业经理",
        "mainline": {"opening": "看穿报价单", "midpoint": "进入商圈", "ending": "登顶"},
        "value_tracks": [{"name": "揭谎", "goal": "攒手术费", "signals": ["拆穿"], "setbacks": ["失手"]}],
        "full_story": "林夜原本写错的故事总览。",
    }
    s2 = {
        "protagonist": {"name": "林夜", "personality": "冷静", "motivation": "攒五十万治手"},
        "supporting_cast": [
            {"name": "陈默", "role": "保安同事", "intro_chapter": 1},
            {"name": "魏东", "role": "物业经理", "intro_chapter": 1},
            {"name": "苏晚晴", "role": "律师", "intro_chapter": 2},
            {"name": "赵海生", "role": "幕后操盘手", "intro_chapter": 8},
        ],
        "emotion_agents": [{"name": "陈默", "feedback": "替读者震惊", "habit": "瞪眼"}],
    }
    s3 = {
        "world_rules": ["每天限用3次", "须近距离看到数字"],
        "foreshadowing_plan": [
            {"seed": "红光编号", "scope": "story", "setup_chapter": 1, "echo_chapters": [3], "payoff": "指向旧案", "payoff_chapter": 8, "owner": "林夜", "status": "planned"}
        ],
        "forbidden": ["第8章前不得揭露赵海生身份"],
        "repaired_full_story": "修复后的完整故事总览。",
        "audit_notes": ["将第3章误写的幕后角色后移至第8章"],
    }
    s4 = {
        "outline": [
            {
                "volume": "第一卷",
                "goal": "保住工作赚第一笔钱",
                "opponents": "魏东",
                "cost": "得罪主管",
                "climax": "当众拆穿假报价",
                "chapters": [
                    {"name": "夜班", "summary": "发现报价虚高", "cause": "报修", "goal": "查验", "choice": "提醒", "cost": "手麻", "effect": "业主起疑", "complication": "魏东找麻烦"},
                    {"name": "报价", "summary": "接下查账委托", "cause": "被压制", "goal": "赚五千", "choice": "接单", "cost": "被盯上", "effect": "林夜拿到五千元预付卡", "complication": "赵海生露面"},
                    {"name": "旧账", "summary": "交出第一批旧账", "cause": "有卡", "goal": "交差", "choice": "核对", "cost": "风险升级", "effect": "锁定假发票", "complication": "主管发难"},
                ],
            }
        ]
    }
    return s1, s2, s3, s4


@pytest.mark.asyncio
async def test_generate_staged_outline_runs_four_stages_and_preserves_contract():
    s1, s2, s3, s4 = _stage_outputs()
    responses = [json.dumps(x, ensure_ascii=False) for x in (s1, s2, s3, s4)]
    prompts = []
    seen_stages = []

    async def fake_complete(messages, cfg, **kwargs):
        prompts.append(messages[1]["content"])
        return responses.pop(0)

    req = so.StagedBuildRequest(
        prompt="手抖保安看穿数字谎言攒钱治手",
        genre="都市",
        audience="男频",
        length="长篇",
        title="我靠手抖成了首富",
        word_count=2200,
        total_chapters=24,
    )
    with patch.object(so, "_complete_with_bounded_thinking", side_effect=fake_complete):
        plan_data, report = await so.generate_staged_outline(req, SimpleNamespace(model="m"), on_stage=seen_stages.append)

    assert seen_stages == ["premise", "characters", "rules_audit", "outline"]
    assert report.stages == ["premise", "characters", "rules_audit", "outline"]
    assert report.audit_notes == ["将第3章误写的幕后角色后移至第8章"]
    assert report.early_cast_count == 3 and report.total_cast_count == 4
    assert plan_data["bible"]["full_story"] == "修复后的完整故事总览。"
    assert plan_data["bible"]["word_count"] == 2200
    assert plan_data["bible"]["total_chapters"] == 24
    # 第4步必须看到修复后的 full_story 与 intro_chapter
    assert "修复后的完整故事总览。" in prompts[3]
    assert "intro_chapter" in prompts[3]
    # 校验捕获了第2章提前提到第8章角色「赵海生」
    assert any("赵海生" in w and "提前提到" in w for w in report.warnings)


def test_validate_flags_literary_drift_and_repeated_actions():
    req = so.StagedBuildRequest(prompt="都市卖馄饨赚钱", genre="都市", length="短篇", total_chapters=8)
    plan_data = {
        "style_note": "纯文学细腻慢节奏",
        "bible": {
            "platform": "纯文学/征文",
            "supporting_cast": [{"name": f"人{i}", "intro_chapter": 1} for i in range(5)],
            "foreshadowing_plan": [{"seed": "玉", "setup_chapter": 5, "payoff_chapter": 2}],
        },
        "outline": [
            {
                "chapters": [
                    {"name": "一", "summary": "开摊", "effect": "林夜接下委托并收下五千元预付卡"},
                    {"name": "二", "summary": "林夜又收下五千元预付卡"},
                ]
            }
        ],
    }
    warnings = so.validate_staged_consistency(plan_data, req, 8)
    assert any("纯文学" in w for w in warnings)
    assert any("配角偏多" in w for w in warnings)
    assert any("伏笔章号异常" in w for w in warnings)
    assert any("疑似重演" in w for w in warnings)
