"""文风指纹服务单测：统计指纹合理性与 LLM 降级。"""
import pytest

from app.services.style_fingerprint import compute_fingerprint, extract_style_profile

SAMPLE = (
    "他站在门口，没动。\n\n"
    "雨下了一整夜，巷子里全是泥。他等了很久。"
    "\n\n"
    "「你来了。」她说。\n"
    "「来了。」他抬头，眼里没有光。\n"
    "她说，你不该来。他说，我不来，谁给你收尸？"
)


def test_compute_fingerprint_fields():
    fp = compute_fingerprint(SAMPLE)
    assert fp["char_count"] > 0
    assert 0 < fp["avg_sentence_len"] < 50
    assert fp["sentence_len_std"] >= 0
    assert 0 <= fp["short_sentence_ratio"] <= 1
    assert 0 <= fp["long_sentence_ratio"] <= 1
    assert fp["comma_density"] >= 0
    assert fp["exclam_density"] >= 0
    assert fp["question_density"] >= 0
    assert fp["para_len_avg"] > 0
    assert 0 <= fp["dialogue_ratio"] <= 1
    assert 0 < fp["han_ttr"] <= 1


def test_compute_fingerprint_empty():
    fp = compute_fingerprint("   ")
    assert fp["char_count"] == 0
    assert fp["avg_sentence_len"] == 0


def test_dialogue_ratio_sense():
    # 带引号对话多的文本 dialogue_ratio 更高
    no_dialogue = "他站在那里看着远方，风从山间吹过来，吹动了他的衣角，也吹乱了他的头发。"
    with_dialogue = "「你到底是谁？」她大声问。「我谁也不是。」他说，「路过而已。」"
    fp1 = compute_fingerprint(no_dialogue)
    fp2 = compute_fingerprint(with_dialogue)
    assert fp2["dialogue_ratio"] > fp1["dialogue_ratio"]


async def test_extract_style_profile_llm_failure_degrades(monkeypatch):
    """LLM 配方提取失败时降级为仅统计指纹，不抛错。"""
    async def fake_extract(text, cfg):
        raise RuntimeError("llm down")
    monkeypatch.setattr(
        "app.services.style_fingerprint.extract_style_constraint", fake_extract
    )
    profile = await extract_style_profile(SAMPLE, cfg=None)
    assert profile["recipe"] == ""
    assert profile["fingerprint"]["char_count"] > 0


@pytest.mark.asyncio
async def test_extract_style_profile_ok(monkeypatch):
    async def fake_extract(text, cfg):
        return {
            "tone": "冷峻克制",
            "pacing": "快节奏",
            "pov": "第三人称限制",
            "dialogue_style": "简短有力",
            "description_density": "重动作白描",
            "sentence_rhythm": "短促有力",
            "taboos": ["不用感叹号"],
        }
    monkeypatch.setattr(
        "app.services.style_fingerprint.extract_style_constraint", fake_extract
    )
    profile = await extract_style_profile(SAMPLE, cfg=None)
    assert "冷峻克制" in profile["recipe"]
    assert profile["fingerprint"]["char_count"] > 0
