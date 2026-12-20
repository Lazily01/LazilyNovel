"""卷末 AI 回填：抽取本卷事实 → LLM 合并回蓝图 → 漂移检测。"""
from __future__ import annotations

import json

from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.services.text_model import EmptyModelResponse, TextModelConfig, complete_chat
from app.utils.llm_json import LLMJSONParseError, parse_llm_json

from ._generate import _collect_chapter_facts

logger = get_logger("services.blueprint.absorb")


# ─── 卷末 AI 回填：抽取本卷事实 → 合并蓝图 → 漂移检测 ─────────────
_ABSORB_SYSTEM = """你是小说创作蓝图维护师。用户提供一份现有蓝图 JSON 和「最近写过的章节内容摘要」，请更新蓝图 JSON。

更新职责（只改需要变的部分，其余原样保留）：
1. progress：written_chapters/current_act/current_volume/next_entry 按摘要推进；next_goals 更新为近期目标
2. characters_state：按摘要中人物结局/现状，更新每个角色的 state（一句话）
3. ability_state：若能力有使用/代价/新限制，更新对应项；新增能力可加入
4. foreshadowing：摘要中出现的新伏笔追加（setup_chapter=摘要起始章，status=live）；摘要中已回收的伏笔置 resolved；发现「提前回收」或「未按计划」的标记 drift 字段并说明
5. discipline：不变
6. spec：不变

检测漂移（写在返回 JSON 的 progress.forbidden 之外，新增顶层字段 "drifts": [{"rule": 蓝图原计划, "actual": 实际发生, "chapter": 章号, "severity": "warn|conflict"}]）

严格只输出更新后的完整蓝图 JSON（保持原有字段结构），不要 markdown、不要解释。"""


async def absorb_volume_facts(
    db: Session,
    story_id: int,
    bp: dict,
    cfg: TextModelConfig,
) -> dict:
    """卷末抽取章节事实 → LLM 合并回蓝图（人物状态/新伏笔/进度/漂移检测）。"""

    facts = _collect_chapter_facts(db, story_id, bp.get("length_type") or "long")
    if not facts or facts.startswith("（暂无"):
        return bp

    bp_json = json.dumps(bp, ensure_ascii=False)
    user_prompt = (
        f"【现有蓝图 JSON】\n{bp_json[:40_000]}\n\n"
        f"【最近章节内容摘要】\n{facts[:20_000]}"
    )
    try:
        raw = await complete_chat(
            [
                {"role": "system", "content": _ABSORB_SYSTEM},
                {"role": "user", "content": user_prompt},
            ],
            cfg,
            timeout=240,
            max_tokens=12_000,
        )
    except EmptyModelResponse:
        logger.warning("卷末回填：模型返回空正文，保持原蓝图")
        return bp  # 回填失败不阻塞，保持原蓝图
    if not raw:
        return bp  # 回填失败不阻塞，保持原蓝图

    try:
        data = parse_llm_json(raw, expect=dict)
    except LLMJSONParseError:
        return bp  # 解析失败不阻塞，保持原蓝图
    # 合并：只接受蓝图已知顶层字段
    for k in ("progress", "characters_state", "ability_state", "foreshadowing"):
        if k in data and isinstance(data[k], list if k != "progress" else dict):
            bp[k] = data[k]
    if isinstance(data.get("drifts"), list):
        bp["drifts"] = data["drifts"]
    return bp
