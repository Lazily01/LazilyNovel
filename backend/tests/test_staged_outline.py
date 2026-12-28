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
    with (
        patch.object(so, "_complete_with_bounded_thinking", side_effect=fake_complete),
        patch.object(so, "complete_chat", side_effect=RuntimeError("offline repair skip")),
    ):
        plan_data, report = await so.generate_staged_outline(
            req,
            SimpleNamespace(model="m"),
            on_stage=seen_stages.append,
            thinking_mode="low",
        )

    assert seen_stages == ["premise", "characters", "rules_audit", "outline"]
    assert report.stages == ["premise", "characters", "rules_audit", "outline"]
    assert report.audit_notes == ["将第3章误写的幕后角色后移至第8章"]
    assert report.early_cast_count == 3 and report.total_cast_count == 4
    assert plan_data["bible"]["platform"] == ""
    assert plan_data["bible"]["full_story"] == "修复后的完整故事总览。"
    assert plan_data["bible"]["word_count"] == 2200
    assert plan_data["bible"]["total_chapters"] == 24
    # 第4步必须看到修复后的 full_story 与 intro_chapter
    assert "修复后的完整故事总览。" in prompts[3]
    assert "intro_chapter" in prompts[3]
    # 校验捕获了第2章提前提到第8章角色「赵海生」
    assert any("赵海生" in w and "提前提到" in w for w in report.warnings)


@pytest.mark.asyncio
async def test_wizard_stream_keeps_previews_separate_from_final_plan(monkeypatch):
    from app.routers import ai

    monkeypatch.setenv("LAZILY_OUTLINE_ENGINE", "staged")
    outputs = list(_stage_outputs())
    outputs[2]["repaired_roles"] = {"陈默": "夜班副队长"}
    with (
        patch.object(ai, "generation_job_service") as jobs,
        patch.object(so, "_call_stage_json", side_effect=outputs),
        patch.object(so, "validate_staged_consistency", return_value=[]),
    ):
        jobs.start_job.return_value = 9
        response = ai.gen_outline(
            ai.GenOutlineIn(prompt="保安查账", length="短篇", platform="七猫"),
            SimpleNamespace(model="m"),
            SimpleNamespace(id=1),
        )
        events = [event async for event in response.body_iterator]

    assert [e["data"] for e in events if e["event"] == "stage"] == [
        "premise", "characters", "rules_audit", "outline", "saving",
    ]
    previews = [json.loads(e["data"]) for e in events if e["event"] == "plan_preview"]
    assert previews[0]["title"] == outputs[0]["title"]
    assert previews[1]["people"][0]["name"] == "林夜"
    assert previews[2]["people"][1]["role"] == "夜班副队长"
    assert previews[3]["chapters"][0]["name"] == "夜班"
    assert "forbidden" not in str(previews) and "full_story" not in str(previews)
    final = json.loads("".join(e["data"] for e in events if e["event"] == "delta"))
    assert final["bible"]["platform"] == "七猫"
    assert events[-1]["event"] == "done"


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


@pytest.mark.asyncio
async def test_thinking_mode_off_and_repaired_roles():
    s1, s2, s3, s4 = _stage_outputs()
    s3["repaired_roles"] = {"陈默": "夜班保安副队长"}
    s4["outline"][0]["chapters"][1]["complication"] = "背后之人露面"
    responses = [json.dumps(x, ensure_ascii=False) for x in (s1, s2, s3, s4)]
    calls = []

    async def fake_off(messages, cfg, **kwargs):
        calls.append(kwargs.get("disable_reasoning"))
        return responses.pop(0)

    req = so.StagedBuildRequest(prompt="测试快档", genre="都市", length="短篇", total_chapters=6)
    with patch.object(so, "complete_chat", side_effect=fake_off):
        plan_data, _ = await so.generate_staged_outline(req, SimpleNamespace(model="m"), thinking_mode="off")
    assert calls == [True, True, True, True]
    roles = {c["name"]: c["role"] for c in plan_data["bible"]["supporting_cast"]}
    assert roles["陈默"] == "夜班保安副队长"


def test_continuity_catches_magnitude_amount_kinship_and_ascii_quotes():
    from app.services.chapter_v2_pipeline import hygiene_warnings_for_v2
    from app.services.continuity import check_continuity

    anchor = "他需要手术费五十万。顾明远是单亲父亲，带着儿子小宇。"
    body = "手术费八万，他攒了不到五千。差额四百八十万。林夜说：“差额差不多有六位数往上。”她哄小宇说：“你顾叔叔回来我就走。”"
    issues = check_continuity(body, [], ["林夜", "顾明远", "小宇"], {}, anchor_text=anchor)
    titles = {i["title"] for i in issues}
    assert "核对金额位数" in titles
    assert "核对「手术费」金额" in titles
    assert "核对称谓「你顾叔叔」" in titles

    hygiene = hygiene_warnings_for_v2('他指着纸上的"南坡禾苗，三日不雨即枯"。')
    assert any(w["code"] == "ascii_quote_style" for w in hygiene)


@pytest.mark.asyncio
async def test_thinking_mode_hybrid_only_thinks_on_audit_and_outline():
    s1, s2, s3, s4 = _stage_outputs()
    s4["outline"][0]["chapters"][1]["complication"] = "背后之人露面"
    off_resps = [json.dumps(s1, ensure_ascii=False), json.dumps(s2, ensure_ascii=False)]
    low_resps = [json.dumps(s3, ensure_ascii=False), json.dumps(s4, ensure_ascii=False)]
    trace = []

    async def fake_off(messages, cfg, **kwargs):
        trace.append(("off", kwargs.get("disable_reasoning")))
        return off_resps.pop(0)

    async def fake_low(messages, cfg, **kwargs):
        trace.append(("low", kwargs.get("budget_tokens")))
        return low_resps.pop(0)

    req = so.StagedBuildRequest(prompt="测试混合档", genre="都市", length="短篇", total_chapters=6)
    with (
        patch.object(so, "complete_chat", side_effect=fake_off),
        patch.object(so, "_complete_with_bounded_thinking", side_effect=fake_low),
    ):
        await so.generate_staged_outline(req, SimpleNamespace(model="m"), thinking_mode="hybrid")
    assert trace == [("off", True), ("off", True), ("low", 1024), ("low", 1024)]


def test_apply_staged_patches_only_updates_exact_matches():
    s1, s2, s3, s4 = _stage_outputs()
    patches = [
        {"scope": "protagonist", "field": "motivation", "before": "五十万", "after": "三十万"},
        {"scope": "cast", "name": "赵海生", "field": "intro_chapter", "before": 8, "after": 2},
        {"scope": "cast", "name": "赵海生", "field": "role", "before": "不存在的原值", "after": "误改"},
        {"scope": "full_story", "before": "误写的", "after": "修正的"},
        {"scope": "foreshadowing", "seed_contains": "红光", "field": "setup_chapter", "before": 1, "after": 2},
        {"scope": "chapter", "chapter": 2, "field": "complication", "before": "赵海生露面", "after": "陌生人露面"},
    ]
    n1, n2, n3, n4, applied = so._apply_staged_patches(s1, s2, s3, s4, patches)
    assert applied == 4
    assert n2["protagonist"]["motivation"] == "攒三十万治手"
    zhao = next(c for c in n2["supporting_cast"] if c["name"] == "赵海生")
    assert zhao["intro_chapter"] == 2
    assert zhao["role"] == "幕后操盘手"
    assert n3["repaired_full_story"] == "修复后的完整故事总览。"
    assert n3["foreshadowing_plan"][0]["setup_chapter"] == 2
    assert n4["outline"][0]["chapters"][1]["complication"] == "陌生人露面"
    assert s2["protagonist"]["motivation"] == "攒五十万治手"


def test_spatial_anchor_from_ws_filters_to_scene_and_caps():
    from app.services.chapter_v2_pipeline import _spatial_anchor_from_ws

    ws = SimpleNamespace(
        location_parents={
            "暗房": "老照相馆",
            "铁皮柜": "大厅",
            "远方雪山": "北境",
        },
        completed_spatial_relations=[
            {"source": "暗房", "target": "柜台", "value": "隔着一道门帘连通", "evidence_chapters": [1]},
            {"source": "暗房", "target": "校验用第八章地点", "value": "校验暗门", "evidence_chapters": [8]},
            {"source": "暗房", "target": "无来源密室", "value": "未注明章号"},
            {"source": "港口", "target": "灯塔", "value": "海路相通", "evidence_chapters": [1]},
        ],
    )
    out = _spatial_anchor_from_ws(ws, "唐梨走进暗房检查底片。", chapter_number=2)
    assert "暗房 位于 老照相馆 内" in out
    assert "暗房 ↔ 柜台：隔着一道门帘连通" in out
    assert "校验用第八章地点" not in out
    assert "无来源密室" not in out
    assert "远方雪山" not in out
    assert "港口" not in out


def test_validate_staged_consistency_reads_protagonist_age_field():
    req = so.StagedBuildRequest(prompt="悬疑照相馆", genre="悬疑", length="短篇", total_chapters=8)
    plan_data = {
        "style_note": "冷峻克制",
        "bible": {
            "platform": "",
            "protagonist": {"name": "林晚", "age": 24, "gender": "女"},
            "supporting_cast": [{"name": "陈伯", "intro_chapter": 1}],
            "foreshadowing_plan": [],
            "full_story": "林晚调查孪生姐姐三十年前被送养的旧案。",
        },
        "outline": [{"chapters": [{"name": "一", "summary": "开场"}]}],
    }
    warnings = so.validate_staged_consistency(plan_data, req, 1)
    assert any("年龄与往事年份矛盾" in w for w in warnings)


def test_validate_staged_consistency_flags_missing_parent_in_recent_photo():
    req = so.StagedBuildRequest(prompt="悬疑照相馆", genre="悬疑", length="短篇", total_chapters=8)
    plan_data = {
        "style_note": "冷峻克制",
        "bible": {
            "platform": "",
            "protagonist": {"name": "唐梨", "age": 26, "gender": "女"},
            "supporting_cast": [{"name": "顾念", "intro_chapter": 1}],
            "foreshadowing_plan": [],
            "full_story": "顾念要取自己十八岁生日那天拍的全家福底片。冲洗后看见照片里四人：顾念、她爸、她妈、她弟——但母亲在她周岁前就失踪了。",
        },
        "outline": [{"chapters": [{"name": "一", "summary": "开场"}]}],
    }
    warnings = so.validate_staged_consistency(plan_data, req, 1)
    assert any("母亲" in w and "时间线待核" in w for w in warnings)

    ok_plan = {
        **plan_data,
        "bible": {
            **plan_data["bible"],
            "full_story": "她翻出童年拍的全家福，照片里有母亲；母亲在她周岁后失踪。",
        },
    }
    assert not any("时间线待核" in w for w in so.validate_staged_consistency(ok_plan, req, 1))


def test_validate_staged_consistency_strips_leading_particle_from_foreshadow_key():
    req = so.StagedBuildRequest(prompt="悬疑医院", genre="悬疑", length="中篇", total_chapters=60)
    plan_data = {
        "style_note": "冷峻克制",
        "bible": {
            "platform": "",
            "protagonist": {"name": "陆离", "gender": "女"},
            "supporting_cast": [{"name": "宋岚", "intro_chapter": 1}],
            "foreshadowing_plan": [{"seed": "异常的心电图", "setup_chapter": 7, "payoff_chapter": 12}],
            "full_story": "医院空白病历。",
        },
        "outline": [{"chapters": [
            {"name": "一", "summary": "开场"},
            {"name": "二", "summary": "她看到一张异常心电图。"},
        ]}],
    }
    warnings = so.validate_staged_consistency(plan_data, req, 2)
    assert any("「心电图」" in w for w in warnings)
    assert not any("「的心电图」" in w for w in warnings)


def test_validate_staged_consistency_flags_forbidden_role_in_early_chapter_title():
    req = so.StagedBuildRequest(prompt="悬疑修表铺", genre="悬疑", length="短篇", total_chapters=8)
    plan_data = {
        "style_note": "冷峻克制",
        "bible": {
            "platform": "",
            "protagonist": {"name": "陈砚", "gender": "男"},
            "supporting_cast": [
                {"name": "周海建", "intro_chapter": 2},
                {"name": "林微", "intro_chapter": 7},
            ],
            "foreshadowing_plan": [],
            "forbidden": ["不能提前暴露林微的真实身份，所有她出场必须保持伪装老人形象，直到第8章揭晓"],
            "full_story": "修表匠卷入旧案。",
        },
        "outline": [{"chapters": [
            {"name": f"第{i}章占位", "summary": "推进"} for i in range(1, 7)
        ] + [
            {"name": "林微的真话", "summary": "老人摊牌"},
            {"name": "表盘坠楼时刻", "summary": "收网"},
        ]}],
    }
    warnings = so.validate_staged_consistency(plan_data, req, 8)
    assert any("第 7 章章名提前暴露禁泄" in w and "林微" in w for w in warnings)

    # 揭晓章及之后出现角色名，或作为「察觉方」出现，不应误报
    ok_plan = {
        **plan_data,
        "bible": {
            **plan_data["bible"],
            "forbidden": [
                "不能提前暴露林微的真实身份，直到第7章揭晓",
                "不得让周海建在第6章之前察觉真相",
            ],
        },
        "outline": [{"chapters": [
            {"name": "周海建施压", "summary": "推进"} if i == 2 else {"name": f"占位{i}", "summary": "推进"}
            for i in range(1, 7)
        ] + [
            {"name": "林微的真话", "summary": "揭晓"},
            {"name": "表盘坠楼时刻", "summary": "收网"},
        ]}],
    }
    assert not any("章名提前暴露禁泄" in w for w in so.validate_staged_consistency(ok_plan, req, 8))
