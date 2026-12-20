"""写作意图兜底：AI 把正文写在回复里而不是落库时，必须提示可保存。"""
from __future__ import annotations

from app.routers.ai_conversations import _should_suggest_save

LONG_PROSE = "雨是在江砚接单前半小时落下来的。" * 30


def test_plain_write_request_triggers_save_suggestion():
    assert _should_suggest_save("请写第1章", LONG_PROSE, False) is True
    assert _should_suggest_save("写第12章", LONG_PROSE, False) is True
    assert _should_suggest_save("继续写", LONG_PROSE, False) is True


def test_successful_write_or_short_reply_does_not_suggest():
    assert _should_suggest_save("请写第1章", LONG_PROSE, True) is False
    assert _should_suggest_save("请写第1章", "已经写入第1章，2337 字。", False) is False
    assert _should_suggest_save("这章节奏怎么样", LONG_PROSE, False) is False
