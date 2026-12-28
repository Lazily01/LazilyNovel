"""零 LLM 跨章表达去重与活人感扫描器测试。"""
from __future__ import annotations

from app.services import prose_hygiene_lint as lint


def test_cross_chapter_simile_catches_reordered_repeat():
    prev = ["那两个字在她脑海里回响，像一枚硬币掉进深井，迟迟落不到底。"]
    cur = "隔着两扇门，那声响又轻又远，像落进深井里的一枚硬币。她站在窗边没有说话。"
    res = lint.scan_prose_slop(cur, prev)
    assert any(f["category"] == "repeat_simile" for f in res["findings"])
    hit = next(f for f in res["findings"] if f["category"] == "repeat_simile")
    assert hit["quote"] in cur
    assert "硬币" in hit["reason"]


def test_negative_parallelism_grants_first_use_free_pass():
    one = "她不是在害怕，是在犹豫。"
    assert not any(f["category"] == "neg_parallel" for f in lint.scan_prose_slop(one)["findings"])

    two = "她不是在害怕，是在犹豫。林晚抬头看他。这不是巧合，是有人故意放出来的。"
    res = lint.scan_prose_slop(two)
    hits = [f for f in res["findings"] if f["category"] == "neg_parallel"]
    assert len(hits) == 1
    assert "巧合" in hits[0]["quote"]


def test_tic_repeat_and_closing_echo_and_freshness_memo():
    prev = [
        "他顿了顿，没有说话。他再次顿了顿。\n\n"
        "林晚盯着门把手，指尖按在抽屉上，沉默了很久。窗外暮色沉了下来。"
    ]
    memo = lint.build_prewrite_freshness_memo(prev, chapter_number=2)
    assert "顿了顿" in memo
    assert "收尾" in memo

    cur = (
        "林晚顿了顿，又顿了顿，最后还是顿了顿。\n\n"
        "林晚盯着门把手，指尖按在抽屉上，沉默了很久。"
    )
    res = lint.scan_prose_slop(cur, prev)
    cats = {f["category"] for f in res["findings"]}
    assert "tic_repeat" in cats
    assert "closing_echo" in cats
    for f in res["findings"]:
        assert f["quote"] in cur


def test_first_chapter_memo_is_empty():
    assert lint.build_prewrite_freshness_memo(["像一枚硬币掉进深井"], chapter_number=1) == ""


def test_closing_cliche_triggers_memo_on_single_strong_marker():
    prev = ["他站起来走出门，掌心那道旧伤疤还在发烫。"]
    memo = lint.build_prewrite_freshness_memo(prev, chapter_number=2)
    assert "发烫" in memo
    assert "换一种落点" in memo


def test_parallel_triplet_and_short_punch_run():
    triplet = "同一家人，同一扇门，同一个下午。"
    res = lint.scan_prose_slop(triplet)
    hits = [f for f in res["findings"] if f["category"] == "parallel_triplet"]
    assert len(hits) == 1
    assert hits[0]["quote"] in triplet

    ordinal = "第一份卷宗缺页，第二份印泥未干，第三份干脆空着。"
    res_ord = lint.scan_prose_slop(ordinal)
    assert any(f["category"] == "parallel_triplet" for f in res_ord["findings"])

    punches = "灯灭了。\n\n门开了。\n\n风停了。\n\n他站在原地。"
    res_p = lint.scan_prose_slop(punches)
    p_hits = [f for f in res_p["findings"] if f["category"] == "short_punch_run"]
    assert len(p_hits) == 1
    assert p_hits[0]["quote"] in punches

    dialogue = "“走吧。”\n\n“不行。”\n\n“为什么？”\n\n“太晚了。”"
    assert not any(f["category"] == "short_punch_run" for f in lint.scan_prose_slop(dialogue)["findings"])

    # 同一首段同时命中三连排比与短促连排时，两种类别都应保留
    both = "同一家人，同一扇门，同一个下午。\n\n灯灭了。\n\n门开了。\n\n风停了。"
    both_cats = {f["category"] for f in lint.scan_prose_slop(both)["findings"]}
    assert "parallel_triplet" in both_cats and "short_punch_run" in both_cats
