"""批量冲突检查逐章使用当时已经发生的事实。"""

import pytest

from app.core.analysis_engine import ensure_analysis_engine_importable

ensure_analysis_engine_importable()
from src.api.routes import conflicts


@pytest.mark.asyncio
async def test_conflict_check_does_not_use_current_or_future_chapter_as_evidence(monkeypatch):
    async def novel(_novel_id):
        return {"total_chapters": 2}

    async def chapters(_novel_id):
        return [{"chapter_num": 1}, {"chapter_num": 2}]

    async def content(_novel_id, chapter_number):
        return {"content": f"第{chapter_number}章正文"}

    scope_calls = []

    async def world_state(_novel_id, *, chapter_end, focus_text):
        scope_calls.append((chapter_end, focus_text))
        return f"截至第{chapter_end}章"

    async def check(text, world_state):
        assert world_state == f"截至第{int(text[1]) - 1}章"
        return []

    monkeypatch.setattr(conflicts.novel_store, "get_novel", novel)
    monkeypatch.setattr(conflicts.chapter_store, "list_chapters", chapters)
    monkeypatch.setattr(conflicts.chapter_store, "get_chapter_content", content)
    monkeypatch.setattr(conflicts, "load_world_state", world_state)
    monkeypatch.setattr(conflicts, "check_chapter_consistency", check)

    result = await conflicts.run_conflict_check("130")

    assert scope_calls == [(0, "第1章正文"), (1, "第2章正文")]
    assert result["checked_chapters"] == [1, 2]


@pytest.mark.asyncio
async def test_conflict_check_does_not_count_uncertain_model_claims(monkeypatch):
    async def novel(_id):
        return {"total_chapters": 1}

    async def chapters(_id):
        return [{"chapter_num": 1}]

    async def content(_id, _n):
        return {"content": "章节正文"}

    async def world(_id, **_kw):
        return "前文事实"

    async def check(_text, world_state):
        assert world_state == "前文事实"
        return [
            {"sentence": "钟面写错", "issue": "钟面错误", "severity": "high", "status": "confirmed"},
            {"sentence": "硬币另一面磨损", "issue": "可能冲突", "severity": "medium", "status": "uncertain"},
        ]

    monkeypatch.setattr(conflicts.novel_store, "get_novel", novel)
    monkeypatch.setattr(conflicts.chapter_store, "list_chapters", chapters)
    monkeypatch.setattr(conflicts.chapter_store, "get_chapter_content", content)
    monkeypatch.setattr(conflicts, "load_world_state", world)
    monkeypatch.setattr(conflicts, "check_chapter_consistency", check)

    result = await conflicts.run_conflict_check("131")
    assert result["total"] == 1
    assert result["unverified_total"] == 1
    assert result["unverified"][0]["severity"] == "待核"
