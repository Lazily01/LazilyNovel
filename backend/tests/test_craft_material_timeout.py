"""创作材料生成不能把建书任务无限期卡在 40%。"""
from __future__ import annotations

import asyncio

import pytest

from app.services import craft_material_generator, text_model


@pytest.mark.asyncio
async def test_material_generation_gives_up_after_timeout(monkeypatch):
    async def hanging(*_args, **_kwargs):
        await asyncio.sleep(5)
        return "should not arrive"

    monkeypatch.setattr(text_model, "complete_chat", hanging)
    monkeypatch.setattr(craft_material_generator, "_MATERIAL_TIMEOUT_S", 0.01)
    errs: list[str] = []
    materials = await craft_material_generator.generate_craft_materials(
        object(), title="测试书", bible={"premise": "x"}, outline=[], errors=errs,
    )
    assert materials == {}
    assert any("角色DNA" in e and "超时" in e for e in errs)
    assert any("情绪节拍表" in e and "超时" in e for e in errs)
