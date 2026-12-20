from app.services.conversation_tools.writing._context import _render_world_rule_evidence


def test_world_rule_evidence_uses_current_blueprint_rules():
    result = _render_world_rule_evidence(
        {"rules": ["挂钟永远停在三点十七分。", "挂钟永远停在三点十七分。"]},
        {"world_rules": ["挂钟会走针。"]},
    )

    assert "蓝图原文" in result
    assert result.count("挂钟永远停在三点十七分。") == 1
    assert "挂钟会走针。" not in result


def test_world_rule_evidence_falls_back_to_bible():
    result = _render_world_rule_evidence({}, {"world_rules": ["红线预示有人消失。"]})

    assert "故事圣经原文" in result
    assert "红线预示有人消失。" in result
