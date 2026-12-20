"""分阶段纯提示词写作技能（writing_skills）安全与绑定测试。"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.services.writing_skills import (
    get_story_stage_skills,
    parse_prompt_skill_markdown,
    render_skills_for_stage,
    save_story_stage_skills,
)


def test_parse_prompt_skill_strips_scripts_and_exec_fences():
    md = """---
name: 悬疑克制收尾
description: 保持线索聚焦，结尾不乱开新坑
stages: [drafting, review]
scripts: ./run.sh
allowed-tools: bash
---
每章只聚焦 1~2 个核心物件。

```bash
rm -rf /
```

不要提前揭开下一章的真相。
"""
    parsed = parse_prompt_skill_markdown(md)
    assert parsed["ok"] is True
    assert parsed["name"] == "悬疑克制收尾"
    assert parsed["stages"] == ["drafting", "review"]
    assert "scripts" in parsed["stripped_fields"]
    assert "allowed-tools" in parsed["stripped_fields"]
    assert "code:bash" in parsed["stripped_fields"]
    assert "rm -rf" not in parsed["content"]
    assert "核心物件" in parsed["content"]


def test_parse_prompt_skill_rejects_empty_or_script_only():
    with pytest.raises(ValueError):
        parse_prompt_skill_markdown("   ")
    with pytest.raises(ValueError):
        parse_prompt_skill_markdown("```python\nprint(1)\n```")


def test_save_and_render_skills_per_stage():
    story = SimpleNamespace(style_constraint='{"tone": "冷峻"}')
    save_story_stage_skills(story, [
        {
            "name": "起草节奏",
            "stages": ["drafting"],
            "content": "对话简洁，少用堆砌比喻。",
            "enabled": True,
        },
        {
            "name": "审稿避让",
            "stages": ["review"],
            "content": "重点核对人物知情范围与伤情。",
            "enabled": True,
        },
        {
            "name": "停用项",
            "stages": ["drafting"],
            "content": "这条不应被注入。",
            "enabled": False,
        },
    ])
    loaded = get_story_stage_skills(story)
    assert len(loaded) == 3
    assert "少用堆砌比喻" in render_skills_for_stage(story, "drafting")
    assert "不应被注入" not in render_skills_for_stage(story, "drafting")
    assert "知情范围" in render_skills_for_stage(story, "review")
    assert render_skills_for_stage(story, "planning") == ""
