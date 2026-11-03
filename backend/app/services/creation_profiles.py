"""建书形态的唯一口径：短篇 / 中篇 / 长篇 / 短剧。

前端首页的篇幅选项、向导文案、规划 prompt、Story.length_type 和蓝图形态
必须从这里对齐，不能再出现“选了中篇，实际按长篇跑”这种静默降级。
"""
from __future__ import annotations

from typing import Any


PROFILES: dict[str, dict[str, Any]] = {
    "short": {
        "id": "short",
        "label": "短篇",
        "length_type": "short",
        "form": "novel",
        "unit": "章",
        "total_words": [10_000, 30_000],
        "chapters": [5, 10],
        "default_chapters": 8,
        "default_words": 2_000,
        "word_presets": [1_500, 2_000, 3_000],
        "budgets": {
            "core_characters": 4,
            "foreshadowing_plan": 8,
            "active_foreshadowing": 4,
        },
        "minimums": {"characters": 3, "foreshadowing": 4},
        "full_story_min_chars": 300,
        "planning_rules": (
            "短篇：只写一条主线，5-10 章内完成起承转合；不要分卷，不要铺百万字长线。"
            "第 1 章必须让主角、核心冲突和第一个钩子同时登场；中段只保留一条主要阻力，"
            "结尾必须完成情绪或因果闭环，不能把短篇写成长篇前传。"
        ),
    },
    "medium": {
        "id": "medium",
        "label": "中篇",
        "length_type": "medium",
        "form": "novel",
        "unit": "章",
        "total_words": [100_000, 300_000],
        "chapters": [40, 100],
        "default_chapters": 60,
        "default_words": 2_000,
        "word_presets": [1_500, 2_000, 3_000],
        "budgets": {
            "core_characters": 10,
            "foreshadowing_plan": 15,
            "active_foreshadowing": 8,
        },
        "minimums": {"characters": 6, "foreshadowing": 8},
        "full_story_min_chars": 500,
        "planning_rules": (
            "中篇：一条主线加 2-3 条可收束的支线，40-100 章完成完整故事，"
            "按 2-4 个阶段推进；每阶段都要有目标、阻力和阶段性兑现，"
            "不要按百万字长篇铺千章，也不要把所有支线拖到结尾才处理。"
        ),
    },
    "long": {
        "id": "long",
        "label": "长篇",
        "length_type": "long",
        "form": "novel",
        "unit": "章",
        "total_words": [800_000, 2_000_000],
        "chapters": [300, 1_000],
        "default_chapters": 1_000,
        "default_words": 2_000,
        "word_presets": [1_500, 2_000, 3_000],
        "budgets": {
            "core_characters": 18,
            "foreshadowing_plan": 24,
            "active_foreshadowing": 12,
        },
        "minimums": {"characters": 8, "foreshadowing": 10},
        "full_story_min_chars": 800,
        "planning_rules": (
            "长篇：按多卷连载设计，首批只出 1-2 卷、合计 10-12 章，至少覆盖前 10 章；"
            "明确长线主线、卷级目标和可持续的升级/冲突空间，后续卷章由后台增量规划。"
            "不要把首批大纲伪装成全书所有章节。"
        ),
    },
    "script": {
        "id": "script",
        "label": "短剧",
        "length_type": "script",
        "form": "script",
        "unit": "集",
        "episodes": [30, 100],
        "default_episodes": 60,
        "minutes": [2, 5],
        "default_minutes": 3,
        "budgets": {
            "core_characters": 8,
            "foreshadowing_plan": 10,
            "active_foreshadowing": 6,
        },
        "minimums": {"characters": 4, "foreshadowing": 6},
        "full_story_min_chars": 300,
        "planning_rules": (
            "短剧：按分集剧本设计，不写卷章小说；每集 2-5 分钟，"
            "每集必须有明确冲突推进和卡点，先出剧眼、人物、场景、爽点/反转、分集梗概五件套。"
        ),
    },
}


def resolve_creation_profile(length_raw: str) -> dict[str, Any]:
    """把首页/旧客户端的篇幅文案解析成唯一 profile。

    兼容历史值：`中篇小说 (10~30万字)`、`短篇故事 (3万字以内)`、`短剧`、`script`。
    """
    text = (length_raw or "").strip()
    low = text.lower()
    if "短剧" in text or "剧本" in text or low in ("script", "screenplay"):
        return PROFILES["script"]
    if "中篇" in text or "10~30" in text or "10-30" in text:
        return PROFILES["medium"]
    if "短篇" in text or "3万" in text or low == "short":
        return PROFILES["short"]
    return PROFILES["long"]


def length_type_for(length_raw: str) -> str:
    return str(resolve_creation_profile(length_raw)["length_type"])


def profile_prompt_block(profile: dict[str, Any]) -> str:
    """给规划模型的形态硬约束，避免所有入口共用同一套长篇模板。"""
    budgets = profile.get("budgets") or {}
    budget_line = ""
    if budgets:
        minimums = profile.get("minimums") or {}
        budget_line = (
            f"\n人物预算：核心人物约 {budgets.get('core_characters', 0)} 人；"
            f"伏笔预算：计划约 {budgets.get('foreshadowing_plan', 0)} 条，"
            f"当前活跃约 {budgets.get('active_foreshadowing', 0)} 条。"
            f"\n硬性最低量：本次至少写 {minimums.get('characters', 0)} 个有名有作用的人物，"
            f"至少写 {minimums.get('foreshadowing', 0)} 条可追踪伏笔（每条必须有 seed、setup、payoff）。"
            f"`full_story` 至少 {profile.get('full_story_min_chars', 0)} 个中文字，"
            "要写清开局、推进、转折、代价和结局，不能只写一段主题概述。"
            "先满足最低量，再按预算扩展到真正有作用的数量；长篇后续可增量补，不能一次编满。"
        )
    return f"【建书形态：{profile['label']}】\n{profile['planning_rules']}{budget_line}"
