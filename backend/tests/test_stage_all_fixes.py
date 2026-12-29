"""回归测试：Batch A/B/C 修复的中文数字、思考档位钳制、去味扫描与蓝图守卫。"""

from __future__ import annotations

from types import SimpleNamespace

from app.services import blueprint_state_guard as bsg
from app.services.continuity import check_continuity
from app.services.prose_hygiene_lint import scan_prose_slop
from app.services.text_model import (
    _apply_thinking_policy,
    reasoning_extra_for_effort,
    resolve_reasoning_effort,
)
from shared.chinese_numbers import parse_integer


def test_parse_integer_handles_colloquial_chinese_numbers():
    assert parse_integer("三千二") == 3200
    assert parse_integer("一万二") == 12000
    assert parse_integer("两千五") == 2500
    assert parse_integer("三百五") == 350
    assert parse_integer("三千零二") == 3002
    assert parse_integer("三千零二十") == 3020
    assert parse_integer("一万二千三") == 12300


def test_continuity_avoids_father_false_positives_and_catches_decimals():
    anchor = "主角林夜是单亲父亲。作为单亲父亲，林建国不是林晚的父亲。手术费只要50.5万。"
    body = "他哄小宇说：“你主叔叔明天回来。”你作叔叔也在。手术费只要8万。"
    issues = check_continuity(body, [], ["林夜", "林建国", "林晚", "小宇"], {}, anchor_text=anchor)
    titles = {i["title"] for i in issues}
    assert "核对称谓「你主叔叔」" not in titles
    assert "核对称谓「你作叔叔」" not in titles
    assert "核对称谓「你林叔叔」" not in titles
    assert "核对「手术费」金额" in titles

    # 金额位数取最近的一个万级金额，不误拿前文更远的五十万
    body2 = "差额五十万，实际缺口只有四万八，也就五位数。"
    issues2 = check_continuity(body2, [], [], {}, anchor_text="")
    assert not any(i["title"] == "核对金额位数" for i in issues2)


def test_reasoning_effort_caps_downward_and_avoids_conflicting_disabled():
    cfg_capped = SimpleNamespace(
        base_url="https://api.example.com/v1",
        model="m",
        display_name="m",
        capabilities={
            "disable_thinking": True,
            "thinks_by_default": True,
            "thinking_enabled_ok": True,
            "reasoning_effort_supported": True,
            "reasoning_efforts": ["low", "medium"],
        },
    )
    assert resolve_reasoning_effort(cfg_capped, "high") == "medium"
    assert reasoning_extra_for_effort(cfg_capped, "high") == {"reasoning_effort": "medium"}

    payload = {"reasoning_effort": "medium", "max_tokens": 800}
    _apply_thinking_policy(payload, cfg_capped, disable_reasoning=True, max_tokens=800)
    assert "thinking" not in payload
    assert payload["max_tokens"] == 1500


def test_simile_scanner_catches_rutong_ban_and_fourth_match():
    text = (
        "地裂如同龟壳。"
        "他冷得像块冰。"
        "雾气血丝般蔓延。"
        "她的眼神犹如刀锋。"
    )
    res = scan_prose_slop(text)
    assert res["simile_count"] >= 4
    assert any(f["category"] == "simile_density" for f in res["findings"])


def test_check_upcoming_blueprints_flags_deceased_and_destroyed_with_hash():
    upcoming = [
        {"number": 4, "name": "重逢", "summary": "王五拿着愿纸来找主角商议。"},
        {"number": 5, "name": "祭奠", "summary": "众人前往王五的墓前献花。"},
    ]
    suggestions = bsg.check_upcoming_blueprints(
        3,
        "王五当场身亡。那张愿纸彻底烧成灰。",
        upcoming,
        ["王五"],
    )
    kinds = {(s["chapter_number"], s["kind"], s["entity"]) for s in suggestions}
    assert (4, "deceased_character_planned", "王五") in kinds
    assert (4, "destroyed_item_planned", "愿纸") in kinds
    assert not any(s["chapter_number"] == 5 for s in suggestions)
    assert all(s["blueprint_hash"] for s in suggestions)


def test_clean_v2_draft_output_fixes_reversed_curly_quotes_safely():
    from app.services.chapter_v2_pipeline import clean_v2_draft_output

    bad = (
        "“差一点。“林夜说，”第三把的时候，他换了个记号。“\n\n"
        "李强愣了愣：“换记号了？那你怎么还——“\n\n"
        "正常段：“你先别动。”\n\n"
        "跨段引号：“这一段话还没说完，"
    )
    cleaned = clean_v2_draft_output(bad)
    lines = cleaned.split("\n\n")
    assert lines[0] == "“差一点。”林夜说，“第三把的时候，他换了个记号。”"
    assert lines[1] == "李强愣了愣：“换记号了？那你怎么还——”"
    assert lines[2] == "正常段：“你先别动。”"
    assert lines[3] == "跨段引号：“这一段话还没说完，"


def test_continuity_catches_savings_shortfall_arithmetic_drift():
    bad = "张建军给的两万整，赌局赢一万五，一共三万五。他翻开存折——下季度费用两万六，还差一万二。"
    issues = check_continuity(bad, [], [], {})
    assert any(i["title"] == "核对收支差额" for i in issues)

    bad2 = "手里攒了两万块。下季度费用两万六，还差一万二。"
    issues2 = check_continuity(bad2, [], [], {})
    assert any(i["title"] == "核对收支差额" for i in issues2)

    good = "手里攒了两万块。下季度费用两万六，还差六千。"
    assert not any(i["title"] == "核对收支差额" for i in check_continuity(good, [], [], {}))

    hypo = "如果手里攒了两万块，费用两万六，还差一万二。"
    assert not any(i["title"] == "核对收支差额" for i in check_continuity(hypo, [], [], {}))


def test_invalidate_analyzer_llm_swallows_non_import_errors(monkeypatch):
    import sys
    import types
    from app.routers.llm_endpoints import _invalidate_analyzer_llm

    fake_mod = types.ModuleType("src.infra.llm_client")

    def boom():
        raise RuntimeError("pysqlite is not async")

    fake_mod.invalidate_llm_client = boom
    fake_emb = types.ModuleType("src.services.embedding_service")
    fake_emb.invalidate_embedding_fn = lambda: None
    monkeypatch.setitem(sys.modules, "src.infra.llm_client", fake_mod)
    monkeypatch.setitem(sys.modules, "src.services.embedding_service", fake_emb)
    _invalidate_analyzer_llm()  # 不得抛出异常


def test_auto_trim_excess_similes_skips_low_and_trims_high(monkeypatch):
    import asyncio
    import json
    from app.services import chapter_v2_pipeline as pipe

    calls = []

    async def fake_complete(messages, cfg, **kwargs):
        calls.append((messages, kwargs))
        return json.dumps({
            "rewrites": [
                {"id": 0, "after": "地缝干得发白，风吹过田埂扬起一层灰。"},
                {"id": 1, "after": "他喉咙发干，好半天才挤出一句话。"},
                {"id": 2, "after": "无效改写"},  # 太短，应被丢弃
            ]
        }, ensure_ascii=False)

    monkeypatch.setattr(pipe, "complete_chat", fake_complete)
    cfg = SimpleNamespace(model="m")

    # 低于阈值：0 次调用
    low_body = "天像灰布。\n\n她心里像块石头。"
    out, trimmed = asyncio.run(pipe.auto_trim_excess_similes({}, low_body, cfg, threshold=8))
    assert out == low_body and trimmed == 0 and len(calls) == 0

    # 高于阈值：单次快呼，保留前 2 处，替换后续扎堆段，丢弃过短改写
    high_body = "\n\n".join([
        "天像灰布，雨像针一样砸下来。",
        "地缝干得像老树皮，田埂裂得像干龟壳。",
        "他喉咙干得像搓了把沙，后背凉得像泼了井水。",
        "那道裂缝像一条黑线，又像一根生锈的铁丝，长在铜镜背面。",
        "风像刀子一样刮过来，窗纸响得像破鼓面。",
    ])
    out2, trimmed2 = asyncio.run(pipe.auto_trim_excess_similes({}, high_body, cfg, threshold=8))
    assert len(calls) == 1
    assert calls[0][1].get("disable_reasoning") is True
    assert trimmed2 >= 4
    assert "地缝干得发白" in out2
    assert "他喉咙发干" in out2
    assert "长在铜镜背面" in out2  # 过短无效改写被丢弃，保留原文

    # 环境变量关闭时跳过
    monkeypatch.setenv("LAZILY_AUTO_TRIM_SIMILES", "0")
    out3, trimmed3 = asyncio.run(pipe.auto_trim_excess_similes({}, high_body, cfg, threshold=8))
    assert out3 == high_body and trimmed3 == 0 and len(calls) == 1


def test_staged_outline_repairs_early_cast_leak(monkeypatch):
    import asyncio
    from app.services import staged_outline as so

    stage_calls = []

    async def fake_stage_json(sys_p, user_p, cfg, stage_name, **kwargs):
        stage_calls.append(stage_name)
        if stage_name == "定调与前提":
            return {"title": "测试书", "premise": "一个测试前提", "full_story": "全书", "style_note": "直白"}
        if stage_name == "核心人物卡":
            return {
                "protagonist": {"name": "林夜"},
                "supporting_cast": [
                    {"name": "李强", "role": "队长", "intro_chapter": 1},
                    {"name": "赵天龙", "role": "幕后老板", "intro_chapter": 6},
                ],
            }
        if stage_name == "硬规则与矛盾自检":
            return {"world_rules": ["规则1"], "foreshadowing_plan": [], "forbidden": [], "audit_notes": []}
        if stage_name == "首批章纲":
            return {
                "outline": [{
                    "volume": "卷一",
                    "chapters": [
                        {"name": "一", "summary": "林夜遇到李强，踩进赵天龙的棋盘。", "cause": "a", "goal": "b", "choice": "c", "cost": "d", "effect": "e", "complication": "f"},
                        {"name": "二", "summary": "升级冲突。", "cause": "a", "goal": "b", "choice": "c", "cost": "d", "effect": "e", "complication": "f"},
                        {"name": "三", "summary": "推进主线。", "cause": "a", "goal": "b", "choice": "c", "cost": "d", "effect": "e", "complication": "f"},
                    ],
                }]
            }
        if stage_name == "修正跨阶段一致性":
            return {
                "patches": [
                    {"scope": "chapter", "chapter": 1, "field": "summary", "before": "赵天龙", "after": "幕后之人"},
                ]
            }
        raise AssertionError(stage_name)

    monkeypatch.setattr(so, "_call_stage_json", fake_stage_json)
    req = so.StagedBuildRequest(prompt="测试都市", length="短篇", total_chapters=3)
    plan, report = asyncio.run(so.generate_staged_outline(req, SimpleNamespace(model="m"), thinking_mode="hybrid"))
    assert "修正跨阶段一致性" in stage_calls
    assert not any("赵天龙" in w for w in report.warnings)
    assert "赵天龙" not in plan["outline"][0]["chapters"][0]["summary"]
    assert any("已自动修复" in n for n in report.audit_notes)


def test_bounded_thinking_and_stream_respect_cfg_reasoning_effort(monkeypatch):
    import asyncio
    from app.services import chapter_v2_pipeline as pipe

    calls = []

    async def fake_complete(messages, cfg, **kwargs):
        calls.append(kwargs)
        return "ok"

    monkeypatch.setattr(pipe, "complete_chat", fake_complete)
    base_caps = {
        "disable_thinking": True,
        "thinks_by_default": True,
        "thinking_enabled_ok": True,
        "reasoning_effort_supported": True,
        "reasoning_efforts": ["low", "medium", "high"],
    }

    cfg_off = SimpleNamespace(model="m", capabilities=base_caps, reasoning_effort="off")
    asyncio.run(pipe._complete_with_bounded_thinking([], cfg_off, timeout=60, max_tokens=2000, budget_tokens=1024))
    assert calls[-1]["disable_reasoning"] is True

    cfg_high = SimpleNamespace(model="m", capabilities=base_caps, reasoning_effort="high")
    asyncio.run(pipe._complete_with_bounded_thinking([], cfg_high, timeout=60, max_tokens=2000, budget_tokens=1024))
    assert calls[-1]["disable_reasoning"] is False
    assert calls[-1]["extra_body"] == {"reasoning_effort": "high"}
    assert calls[-1]["max_tokens"] > 2000

    # respect_cfg_effort=False（如 staged_outline 自己控制档位）忽略 cfg.reasoning_effort
    asyncio.run(pipe._complete_with_bounded_thinking([], cfg_off, timeout=60, max_tokens=2000, budget_tokens=1024, respect_cfg_effort=False))
    assert calls[-1]["disable_reasoning"] is False

    # stream_chapter_single_pass 未传显式参数时也读取 cfg.reasoning_effort
    stream_calls = []

    async def fake_stream(messages, cfg, **kwargs):
        stream_calls.append(kwargs)
        yield "正文"

    monkeypatch.setattr(pipe, "stream_with_system", fake_stream)
    monkeypatch.setattr(pipe, "scene_draft", SimpleNamespace(enabled=lambda ctx: False))
    monkeypatch.setattr(pipe, "build_v2_draft_prompt", lambda *a, **kw: "prompt")
    dummy_ctx = {"chapter_number": 1, "title": "t", "target_words": 2000}

    async def consume():
        return [c async for c in pipe.stream_chapter_single_pass(dummy_ctx, cfg_high)]

    assert asyncio.run(consume()) == ["正文"]
    assert stream_calls[-1]["extra_body"] == {"reasoning_effort": "high"}
    assert stream_calls[-1]["disable_reasoning"] is False


def test_check_story_upcoming_blueprints_reads_blueprint_acts(monkeypatch):
    import app.services.blueprint_service as bp_mod

    fake_story = SimpleNamespace(length_type="long", characters=[])
    fake_bp = {
        "characters_state": [{"name": "赵四"}],
        "acts": [{
            "name": "第一幕",
            "volumes": [{
                "name": "卷一",
                "chapters": [{"number": 4, "name": "对峙", "summary": "赵四带人堵门。"}],
            }],
        }],
    }
    monkeypatch.setattr(bp_mod, "get_story_blueprint", lambda db, sid: fake_bp)
    fake_db = SimpleNamespace(get=lambda cls, sid: fake_story)
    warns = bsg.check_story_upcoming_blueprints(fake_db, 1, 3, "<p>赵四当场身亡。</p>")
    assert len(warns) == 1
    assert warns[0]["chapter_number"] == 4
    assert warns[0]["entity"] == "赵四"
    assert warns[0]["blueprint_hash"]

    # 蓝图缺失时不报错
    monkeypatch.setattr(bp_mod, "get_story_blueprint", lambda db, sid: None)
    assert bsg.check_story_upcoming_blueprints(fake_db, 1, 3, "<p>赵四当场身亡。</p>") == []


def test_landed_facts_time_mismatch_and_cross_artifact_outline_checks():
    from app.services.chapter_v2_pipeline import extract_landed_facts
    from app.services.staged_outline import StagedBuildRequest, validate_staged_consistency

    ch1 = (
        "晚上十一点，林秋蹲在柜子前。袋口写着：“若有人来取，把底片留给他。”\n\n"
        "陈伯说：“等你们姐妹长大成人自己来找他拿的时候，他再把底片交出去。”\n\n"
        "林秋：“姐妹。”陈伯把胶片放回柜台上。"
    )
    facts = extract_landed_facts(ch1, ["林秋", "陈伯"])
    assert "晚上十一点" in facts
    assert "等你们姐妹长大成人" in facts
    assert "若有人来取" in facts

    ch3 = "“陈伯，您白天来取过卷。”"
    issues = check_continuity(ch3, [ch1], ["林秋", "陈伯"], {})
    assert any(i["title"] == "核对见面时段" for i in issues)

    # 交叉校验抓《取相单》同款三类矛盾
    bad_plan = {
        "style_note": "冷峻克制",
        "bible": {
            "platform": "番茄",
            "protagonist": {"name": "林秋", "background": "二十四岁，守着老照相馆。"},
            "supporting_cast": [{"name": "林雪", "role": "林秋的孪生姐姐，三十年前被送养。", "intro_chapter": 7}],
            "world_rules": ["拆迁队明晨六点进场，林秋只能在店铺内搜寻线索。"],
            "foreshadowing_plan": [
                {"seed": "一张医院收据", "setup_chapter": 4, "payoff_chapter": 8, "payoff": "确认身份"},
                {"seed": "底片边缘受潮", "setup_chapter": 2, "payoff_chapter": 6, "payoff": "最终看清两个自己的脸"},
            ],
            "full_story": "林秋今年24岁。",
        },
        "outline": [{
            "chapters": [
                {"name": "取相单", "summary": "发现画面里有两个一模一样的自己。", "effect": "陈伯离去"},
                {"name": "夜翻遗物", "summary": "找到一张医院收据。", "effect": "生疑"},
                {"name": "手记夹页", "summary": "她按地址找到曾与父亲共事的老邻居。", "effect": "得知送养"},
            ]
        }],
    }
    req = StagedBuildRequest(prompt="悬疑照相馆", genre="悬疑", length="短篇", total_chapters=8)
    warns = validate_staged_consistency(bad_plan, req, 8)
    assert any("年龄与往事年份矛盾" in w for w in warns)
    assert any("硬规则限制在室内" in w for w in warns)
    assert any("医院收据" in w and "提前出现" in w for w in warns)
    assert any("提前看清" in w for w in warns)


def test_detect_pending_reveal_overrides_solo_ch2_outline():
    from app.services.chapter_v2_pipeline import detect_pending_reveal

    ch1_tail = (
        "陈伯捏着胶片的手指有点抖，“他说这卷底片里的事，等你们姐妹长大成人自己来找他拿的时候，他再把底片交出去。”\n\n"
        "林秋站在柜台后头：“姐妹。”"
    )
    solo_ch2 = "林秋追出门未果，回店后从牛皮纸袋内侧发现铅笔字迹，翻父亲旧影集夹层找到医院收据。"
    override = detect_pending_reveal(ch1_tail, solo_ch2)
    assert "等你们姐妹长大成人" in override
    assert "优先级修正" in override
    assert "真实对白碰撞" in override

    confront_ch2 = "林秋拦住陈伯当面追问“姐妹”的意思，陈伯沉默拒答。"
    assert detect_pending_reveal(ch1_tail, confront_ch2) == ""


def test_extract_landed_facts_emits_id_and_date_anchors_even_adjacent_to_chinese():
    from app.services.chapter_v2_pipeline import extract_landed_facts

    ch1 = "取相单写着编号A-017，一九六三年五月。盒身贴着标签：“A-017，1963.05，全家福底片”。"
    facts = extract_landed_facts(ch1, ["林秋"], world_rules="底片仅此一卷，不可复制。")
    assert "编号与日期锚点：" in facts
    assert "A-017" in facts
    assert "一九六三年五月" in facts
    assert "1963.05" in facts
    assert "唯一原件不得凭空再造第二份同编号" in facts


def test_continuity_flags_duplicate_unique_id_artifact_adjacent_to_chinese():
    anchor = "取相单是唯一取底凭证，底片仅此一卷，冲洗后不可复制或复原。"
    prev = "抽屉里只有那只黑塑料盒，贴着标签：A-017胶卷，一九六三年五月。"
    body = "何阿姨从铁盒底层又拿出另一卷A-017胶卷，递给林秋看。"
    issues = check_continuity(body, [prev], ["林秋", "何阿姨"], {}, anchor_text=anchor)
    assert any(i["title"] == "核对唯一物件规则" and "A-017" in i["description"] for i in issues)

    single_body = "林秋低头看着手里那卷A-017胶卷，放回柜台。"
    assert not any(i["title"] == "核对唯一物件规则" for i in check_continuity(single_body, [prev], ["林秋"], {}, anchor_text=anchor))


def test_scene_draft_renders_reveal_override_in_planning_and_draft():
    from app.services import scene_draft

    ctx = {
        "chapter_number": 2,
        "title": "夜翻遗物",
        "genre": "悬疑",
        "perspective": "third",
        "summary": "回店翻父亲旧影集。",
        "prev_text": "陈伯说：“等你们姐妹长大成人再来拿。”",
    }
    override = "上章末尾已当面说出震撼原话：「等你们姐妹长大成人再来拿。」"
    materials = scene_draft.assemble(ctx, [], "", reveal_override=override)
    plan_text = "\n".join(materials.plan_request())
    draft_text = "\n".join(materials.draft_request("", 2000, ""))
    assert "剧情优先级修正（高于旧章纲顺序）" in plan_text
    assert override in plan_text
    assert "剧情优先级修正（高于旧章纲顺序）" in draft_text
    assert override in draft_text
    assert "剧情优先级修正" not in "\n".join(
        scene_draft.assemble({**ctx, "chapter_number": 1}, [], "", reveal_override=override).plan_request()
    )


def test_staged_outline_catches_gender_flip_and_same_chapter_prop_contradiction():
    from app.services.staged_outline import StagedBuildRequest, validate_staged_consistency

    req = StagedBuildRequest(prompt="悬疑照相馆", genre="悬疑", length="短篇", total_chapters=8)
    bad_plan = {
        "style_note": "口语短段",
        "bible": {
            "full_story": "唐梨在店里修相机，陈贵上门冷笑喊：“小丫头，底片卖不卖？”",
            "protagonist": {
                "name": "唐梨",
                "gender": "男",
                "drive": "恐惧驱使她迅速行动。",
            },
            "supporting_cast": [
                {"name": "林瑶", "role": "委托女孩", "intro_chapter": 1},
                {"name": "陈贵", "role": "买家", "intro_chapter": 1},
            ],
            "foreshadowing_plan": [],
            "world_rules": [],
        },
        "outline": [
            {
                "volume": "正文",
                "chapters": [
                    {
                        "name": "钥匙押底",
                        "summary": "林瑶进店取走全家福底片离开；当天陈贵出价十万买底片，唐梨拒绝。",
                        "effect": "唐梨收下钥匙。",
                    }
                ],
            }
        ],
    }
    warns = validate_staged_consistency(bad_plan, req, 8)
    assert any("主角性别" in w and "她" in w for w in warns)
    assert any("小丫头" in w for w in warns)
    assert any("道具归属冲突" in w and "底片" in w for w in warns)

    ok_plan = {
        **bad_plan,
        "bible": {
            **bad_plan["bible"],
            "full_story": "唐梨在店里修相机。陈贵上门冷笑说：“小伙子，底片卖不卖？”",
            "protagonist": {"name": "唐梨", "gender": "男", "drive": "恐惧驱使他迅速行动。"},
        },
        "outline": [
            {
                "volume": "正文",
                "chapters": [
                    {
                        "name": "钥匙押底",
                        "summary": "林瑶只取走复印件，原底片留在店里；当天陈贵出价十万买底片，唐梨拒绝。",
                        "effect": "唐梨留住原底片和钥匙。",
                    }
                ],
            }
        ],
    }
    ok_warns = validate_staged_consistency(ok_plan, req, 8)
    assert not any("主角性别" in w or "道具归属冲突" in w for w in ok_warns)

    # 真实 v4 误报回归：主角看到/发现其他男人，不应误判为称主角本人「男人」
    seen_other_plan = {
        **ok_plan,
        "bible": {
            **ok_plan["bible"],
            "full_story": "底片冲出来之后，唐梨发现画面里多了一个人：一个穿蓝布衫的男人站在全家福后排角落。",
            "protagonist": {"name": "唐梨", "gender": "女", "drive": "她想弄清底片真相。"},
        },
    }
    assert not any("主角性别" in w for w in validate_staged_consistency(seen_other_plan, req, 8))

    # 真正误写主角性别（同位语/系动词）仍须检出
    misgendered_plan = {
        **ok_plan,
        "bible": {
            **ok_plan["bible"],
            "full_story": "唐梨，一个穿蓝布衫的男人，推门走进暗房。",
            "protagonist": {"name": "唐梨", "gender": "女", "drive": "她想弄清底片真相。"},
        },
    }
    assert any("主角性别" in w and "男人" in w for w in validate_staged_consistency(misgendered_plan, req, 8))


def test_apply_staged_patches_keeps_cast_role_over_repaired_roles():
    from app.services.staged_outline import StagedBuildRequest, _apply_staged_patches, merge_staged_outline

    s1 = {"title": "书", "premise": "p", "full_story": "全文"}
    s2 = {"protagonist": {"name": "林晚"}, "supporting_cast": [{"name": "陈伯", "role": "旧店主", "intro_chapter": 1}]}
    s3 = {"repaired_roles": {"陈伯": "旧店主"}, "world_rules": [], "foreshadowing_plan": []}
    s4 = {"outline": [{"volume": "正文", "chapters": [{"name": "一", "summary": "s"}]}]}
    ns1, ns2, ns3, ns4, applied = _apply_staged_patches(
        s1, s2, s3, s4, [{"scope": "cast", "name": "陈伯", "field": "role", "before": "旧店主", "after": "退休摄影师"}],
    )
    assert applied == 1
    merged = merge_staged_outline(ns1, ns2, ns3, ns4, StagedBuildRequest(prompt="p", genre="悬疑", length="短篇", total_chapters=1))
    assert merged["bible"]["supporting_cast"][0]["role"] == "退休摄影师"


def test_hygiene_name_check_skips_generic_kinship_suffix():
    from app.services.chapter_v2_pipeline import hygiene_warnings_for_v2

    text = "林小满攥紧钥匙，小声说：“这是我爷爷留给我的。”"
    warns = hygiene_warnings_for_v2(text, canon_names=["林小满", "林爷爷", "陆明远"])
    assert not any(w["code"] == "name_check" for w in warns)

    typo_text = "明远把信封放回抽屉，没再说话。"
    typo_warns = hygiene_warnings_for_v2(typo_text, canon_names=["陆明远"])
    assert any(w["code"] == "name_check" and "陆明远" in w["message"] for w in typo_warns)


def test_locate_quote_in_text_four_tiers_and_rejects_hallucination():
    from app.services.chapter_v2_pipeline import _locate_quote_in_text

    body = "他转身回柜台，把怀表收进一只小铁盒子里，扣紧盖子。\n\n窗外雨停了，太阳晒得路面冒白气。"
    # 1. Exact
    ok1, _, _, q1 = _locate_quote_in_text(body, "把怀表收进一只小铁盒子里")
    assert ok1 and q1 == "把怀表收进一只小铁盒子里"
    # 2. Punctuation / whitespace normalization
    ok2, _, _, q2 = _locate_quote_in_text(body, "窗外雨停了, 太阳晒得路面冒白气.")
    assert ok2 and q2 == "窗外雨停了，太阳晒得路面冒白气。"
    # 3. Ellipsis anchor span
    ok3, _, _, q3 = _locate_quote_in_text(body, "他转身回柜台……扣紧盖子")
    assert ok3 and q3 == "他转身回柜台，把怀表收进一只小铁盒子里，扣紧盖子"
    # 4. Unique high-overlap sentence (minor 1-char paraphrase)
    ok4, _, _, q4 = _locate_quote_in_text(body, "他转身回柜台，把怀表放进一个小铁盒子里，扣紧盖子。")
    assert ok4 and "收进一只小铁盒子里" in q4
    # Reject genuine hallucination
    ok5, _, _, _ = _locate_quote_in_text(body, "警长拔出配枪朝天花板开了一枪，众人惊叫。")
    assert not ok5


def test_auto_review_and_repair_reports_failure_instead_of_silent_none(monkeypatch):
    import asyncio
    from app.exceptions import UpstreamError
    from app.services import chapter_v2_pipeline as p

    async def boom(*_a, **_kw):
        raise UpstreamError("审稿返回的引用均无法在原文中定位")

    monkeypatch.setattr(p, "review_chapter_evidence", boom)
    body = "林晚站在柜台后面检查底片。" * 20
    out_body, review, repaired = asyncio.run(
        p.auto_review_and_repair_v2({"chapter_number": 1, "target_words": 200}, body, review_cfg=None, revise_cfg=None)
    )
    assert out_body == body
    assert repaired == 0
    assert review is not None and review.get("auto_review_failed") is True
    assert "自动审稿未完成" in review["summary"]


def test_fast_auto_write_expands_before_trimming_similes_and_keeps_style_guard(monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from app.services.conversation_tools.writing import tool_write
    from app.services import chapter_v2_pipeline as v2
    from app.services import text_model

    events: list[str] = []
    seen_prompt: list[str] = []

    async def fake_draft(*_a, **_kw):
        yield "林晚推开门，屋里很暗。" * 15

    async def fake_expand(*, messages, **_kw):
        events.append("expand")
        seen_prompt.append(messages[0]["content"])
        yield "林晚推开门，屋里很暗。陈伯抬眼看了她一下。" * 20

    async def fake_trim(_ctx, body, _cfg):
        events.append("trim")
        return body, 2

    async def fake_review(_ctx, body, **_kw):
        events.append("review")
        return body, None, 0

    monkeypatch.setattr(v2, "stream_chapter_single_pass", fake_draft)
    monkeypatch.setattr(text_model, "stream_with_system", fake_expand)
    monkeypatch.setattr(v2, "auto_trim_excess_similes", fake_trim)
    monkeypatch.setattr(v2, "auto_review_and_repair_v2", fake_review)
    monkeypatch.setattr(
        v2,
        "load_v2_chapter_context_async",
        lambda *_a, **_kw: asyncio.sleep(0, result={
            "title": "旧表", "target_words": 1800, "canon_names": ["林晚"],
            "style_note": "短段干脆，少比喻", "preserves_figurative": False,
        }),
    )
    monkeypatch.setattr("app.services.chapter_v2_state.get_short_outline_state", lambda *_a, **_kw: {})
    monkeypatch.setattr("app.services.conversation_tools.writing._commit._commit_chapter_html", lambda *_a, **_kw: None)
    monkeypatch.setattr("app.services.conversation_tools.writing._commit._after_write_sync", lambda *_a, **_kw: None)
    monkeypatch.setattr("app.services.chapter_run.start_run", lambda *_a, **_kw: {"run_id": "qa-run"})
    monkeypatch.setattr("app.services.chapter_run.record_stage", lambda *_a, **_kw: None)
    monkeypatch.setattr("app.services.chapter_run.finish_run", lambda *_a, **_kw: None)
    monkeypatch.setattr(v2, "hygiene_warnings_for_v2", lambda *_a, **_kw: [])

    deps = SimpleNamespace(
        story_id=1, fast_auto_write=True, auto_sync=False, progress=None, chapter_run_id=None,
        turn_retained_drafts={}, turn_draft_reasons={},
        cfg_for=lambda _t: SimpleNamespace(model="m", reasoning_effort="off"),
    )
    ctx = SimpleNamespace(deps=deps)
    info = {"title": "旧表", "target_words": 1800, "content_version": 1, "prev_content_version": 0}
    asyncio.run(tool_write._write_prose_v2(ctx, deps.cfg_for("write"), 1, info, ""))

    assert events == ["expand", "trim", "review"]
    assert "短段干脆，少比喻" in seen_prompt[0]
    assert "禁用装饰性比喻" in seen_prompt[0]
    assert "严禁提前写后续章节情节" in seen_prompt[0]


def test_continuity_skips_person_as_object_and_keeps_moves_alongside_quotes():
    from app.services.continuity import state_evidence

    ev1 = state_evidence("差役把阿炽塞进后厢，哐地锁上铁门。", ["阿炽", "裴肃"])
    assert not any("阿炽" in item["object"] for item in ev1["items"])

    ev2 = state_evidence("阿炽一把将怀里的册子塞进灶台夹层。", ["阿炽", "裴肃"])
    assert any(item["object"] == "册子" and item["holder"] == "阿炽" for item in ev2["items"])

    ev3 = state_evidence("裴肃将册子塞进怀里，冷笑：“明白吗？”", ["阿炽", "灵巡使裴肃"])
    assert any(item["object"] == "册子" and item["holder"] == "裴肃" for item in ev3["items"])


def test_hygiene_flags_brick_paragraphs_and_low_dialogue_only_in_plain_mode():
    from app.services.chapter_v2_pipeline import hygiene_warnings_for_v2

    brick = ("唐梨蹲在柜台后面看底片。" * 42) + "\n\n" + ("他把文件袋放到桌子上反复端详。" * 38)
    warns = hygiene_warnings_for_v2(brick, target_words=1000, preserves_figurative=False)
    codes = {w["code"] for w in warns}
    assert "brick_paragraphs" in codes
    assert "low_dialogue" in codes

    lit_warns = hygiene_warnings_for_v2(brick, target_words=1000, preserves_figurative=True)
    assert "brick_paragraphs" not in {w["code"] for w in lit_warns}

    crisp = "“你确定？”唐梨问。\n\n“确定。”林瑶把钥匙放到柜台上。\n\n“那底片呢？”\n\n“你先留着。”"
    assert "brick_paragraphs" not in {w["code"] for w in hygiene_warnings_for_v2(crisp, target_words=100)}


def test_character_anchors_includes_locked_gender():
    from app.services.chapter_v2_pipeline import _character_anchors

    text = _character_anchors({}, {"protagonist": {"name": "唐梨", "gender": "女", "starting_state": "照相馆修理工"}})
    assert "（女）" in text or "，女）" in text


def test_auto_review_and_repair_v2_single_pass_with_drift_guard(monkeypatch):
    import asyncio
    from app.services import chapter_v2_pipeline as p

    body = (
        "唐梨把黄铜钥匙揣进裤兜，转身推开后门。傍晚六点一刻，红光照相馆的暗室红灯还亮着，"
        "显影盘里三张底片正一张一张往下滴水，水声哗哗地响，把窗外拆迁队的铁锤声压下去半截。"
        "他用毛巾擦干手指，又低头看了眼柜台上的旧取件单，心里把明天的转院押金重新算了一遍。\n\n"
        "陈贵在柜台前敲了敲皮包，笑得不紧不慢：“小丫头，想好了随时找我。十万块就摆在这儿，"
        "等你爹住院缴费单再来催的时候，你可别后悔自己今晚犯轴。”说完他拉上皮包拉链转身就走。\n\n"
        "唐梨摸了摸外套内兜，钥匙还在。"
    )

    async def fake_review(ctx, text, cfg):
        findings = []
        if "外套内兜" in text:
            findings.append({
                "id": "e1",
                "category": "continuity",
                "severity": "error",
                "title": "钥匙口袋矛盾",
                "quote": "唐梨摸了摸外套内兜，钥匙还在。",
                "description": "钥匙之前在裤兜。",
                "suggestion": "改为裤兜。",
                "verified": True,
            })
        findings.append({
            "id": "w1",
            "category": "logic",
            "severity": "warning",
            "title": "仅提醒",
            "quote": "陈贵在柜台前敲了敲皮包",
            "description": "仅警告不应自动改。",
            "suggestion": "",
            "verified": True,
        })
        return {"summary": "发现 2 处硬伤", "findings": findings, "dropped_unverified": 0}

    async def fake_refine(ctx, cur_text, *, quote, description, suggestion, cfg):
        assert quote == "唐梨摸了摸外套内兜，钥匙还在。"
        s = cur_text.index(quote)
        return {
            "start_offset": s,
            "end_offset": s + len(quote),
            "before": quote,
            "after": "唐梨摸了摸裤兜，钥匙还在。",
        }

    monkeypatch.setattr(p, "review_chapter_evidence", fake_review)
    monkeypatch.setattr(p, "refine_paragraph_for_finding", fake_refine)
    monkeypatch.setenv("LAZILY_AUTO_REVIEW_REPAIR", "1")
    new_body, rev, count = asyncio.run(
        p.auto_review_and_repair_v2({"chapter_number": 1}, body, review_cfg=None, revise_cfg=None)
    )
    assert count == 1
    assert "唐梨摸了摸裤兜，钥匙还在。" in new_body
    assert "陈贵在柜台前敲了敲皮包" in new_body
    assert rev is not None and rev["auto_repaired_count"] == 1
    assert [f["id"] for f in rev["findings"]] == ["w1"]


def test_hygiene_flags_ai_summary_and_solo_monologue_endings():
    from app.services.chapter_v2_pipeline import hygiene_warnings_for_v2

    end1 = ("前面剧情正常推进。" * 10) + "唐梨把铁盒盖好，放回原位。声音很轻，像在对自己说话。“这底片不能卖。”"
    end2 = ("前面剧情正常推进。" * 10) + "047。他开始想这个数字会指向一把什么样的锁。"
    good = ("前面剧情正常推进。" * 10) + "门铃响了两声，柜台外站着个穿灰夹克的男人，手里捏着一张医院催缴单。"
    assert "ai_ending_summary" in {w["code"] for w in hygiene_warnings_for_v2(end1, target_words=200)}
    assert "ai_ending_summary" in {w["code"] for w in hygiene_warnings_for_v2(end2, target_words=200)}
    assert "ai_ending_summary" not in {w["code"] for w in hygiene_warnings_for_v2(good, target_words=200)}


def test_plan_outline_retries_once_when_core_tags_missing(monkeypatch):
    import asyncio
    from app.services import chapter_v2_pipeline as p, scene_draft

    calls = {"n": 0}

    async def fake_complete(messages, cfg, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            return '{"items":[{"tag":"避让提示","text":"不要提前剧透"}]}'
        return '{"items":[{"tag":"原目标","text":"查明底片来源"},{"tag":"行动转折","text":"陈母敲门质问"},{"tag":"结尾状态","text":"唐梨收下旧照片"}]}'

    monkeypatch.setattr(p, "_complete_with_bounded_thinking", fake_complete)
    mat = scene_draft.SceneMaterials(opening=False, shared="ctx", planning="", voice="", previous="上章结尾。")
    items = asyncio.run(p._plan_outline({"chapter_number": 3}, None, "", mat))
    assert calls["n"] == 2
    assert any(it["tag"] == "原目标" for it in items)


def test_auto_review_and_repair_edits_quoted_followup_and_reports_unfixed(monkeypatch):
    import asyncio
    from app.services import chapter_v2_pipeline as p

    filler = "照相馆里安静得只有旧挂钟在走。" * 10
    body = (
        f"纸袋还在柜台上，十万块，老周走后她没动过，码得整整齐齐。\n\n{filler}\n\n"
        "她伸手把柜台上那捆现金抽了两扎，搁进包里，其余八万原样塞回纸袋。"
    )
    edited_quotes = []
    review_calls = {"n": 0}

    async def fake_review(ctx, cur_text, cfg):
        review_calls["n"] += 1
        findings = []
        if "纸袋还在柜台上" in cur_text:
            findings.append({
                "id": "ev-1",
                "category": "continuity",
                "severity": "error",
                "title": "老周已带走现金纸袋",
                "quote": "纸袋还在柜台上，十万块，老周走后她没动过，码得整整齐齐。",
                "description": "上章老周已带走十万。",
                "suggestion": "删除“纸袋还在柜台上”及相关描述，并相应删除后文“抽了两扎现金”的动作。",
                "verified": True,
            })
        elif "其余八万" in cur_text:
            findings.append({
                "id": "ev-1-recheck",
                "category": "continuity",
                "severity": "error",
                "title": "仍残留八万现金",
                "quote": "其余八万原样塞回纸袋",
                "description": "后文仍未彻底清理现金。",
                "suggestion": "删除残留现金动作。",
                "verified": True,
            })
        return {"findings": findings, "dropped_unverified": 0}

    async def fake_refine(ctx, cur_text, *, quote, description, suggestion, cfg):
        edited_quotes.append(quote)
        s = cur_text.index(quote)
        if "纸袋还在柜台上" in quote:
            after = "柜台角空着，昨晚被老周带走的牛皮纸袋再没回来。"
        else:
            after = "她伸手把包拉链拉上，只拎起了那只旧工具包，其余八万原样塞回纸袋。"
        return {"start_offset": s, "end_offset": s + len(quote), "before": quote, "after": after}

    monkeypatch.setattr(p, "review_chapter_evidence", fake_review)
    monkeypatch.setattr(p, "refine_paragraph_for_finding", fake_refine)
    monkeypatch.setenv("LAZILY_AUTO_REVIEW_REPAIR", "1")
    new_body, rev, count = asyncio.run(
        p.auto_review_and_repair_v2({"chapter_number": 3}, body, review_cfg=None, revise_cfg=None)
    )
    assert len(edited_quotes) == 2
    assert any("纸袋还在柜台上" in q for q in edited_quotes)
    assert any("现金抽了两扎" in q for q in edited_quotes)
    assert count == 2
    assert review_calls["n"] == 2
    assert "仍有 1 处冲突待核对" in rev["summary"]
    assert rev["findings"][0]["id"] == "ev-1-recheck"
