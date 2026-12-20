"""记忆补抽的阶段可见性：刷新页面后仍能说出「现在做到哪一步」。"""
from __future__ import annotations

import pytest

from app.services import memory_facts


@pytest.mark.asyncio
async def test_active_extraction_surfaces_persisted_stage(monkeypatch):
    async def running(_novel_id: str) -> dict:
        return {
            "id": "task-1", "status": "running", "current_chapter": 7,
            "chapter_start": 1, "chapter_end": 20,
            "timing_summary": {"stage": "提取中"},
        }

    monkeypatch.setattr(memory_facts, "_get_running_task", running)
    active = await memory_facts.get_active_extraction(101)
    assert active["current_chapter"] == 7
    assert active["stage"] == "提取中"


@pytest.mark.asyncio
async def test_active_extraction_tolerates_missing_timing(monkeypatch):
    async def running(_novel_id: str) -> dict:
        return {
            "id": "task-2", "status": "running", "current_chapter": 1,
            "chapter_start": 1, "chapter_end": 3, "timing_summary": None,
        }

    monkeypatch.setattr(memory_facts, "_get_running_task", running)
    active = await memory_facts.get_active_extraction(102)
    assert active["stage"] is None
