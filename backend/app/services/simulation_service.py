"""角色推演模拟服务。

从 prediction_service.py 拆分出，负责让角色在给定情境下自主决策、碰撞产生情节。
"""
from __future__ import annotations

import asyncio

from dataclasses import dataclass, field

from app.core.logging import get_logger
from app.exceptions import UpstreamError
from app.services.prediction_service import WorldSnapshot, _extract_json, _format_world_state
from app.services.text_model import TextModelConfig, complete_chat

logger = get_logger("services.simulation")


@dataclass
class CharacterSimulation:
    character_name: str
    decision: str = ""
    reasoning: str = ""
    emotional_state: str = ""
    next_action: str = ""
    dialogue_preview: str = ""


@dataclass
class SimulationRound:
    round_number: int
    situation: str = ""
    character_simulations: list[CharacterSimulation] = field(default_factory=list)
    outcome: str = ""


@dataclass
class SimulationResult:
    scenario: str = ""
    rounds: list[SimulationRound] = field(default_factory=list)
    climax: str = ""
    unresolved_tensions: list[str] = field(default_factory=list)


_CHARACTER_SIM_PROMPT = """你是一位小说角色推演专家。现在需要模拟角色在特定情境下的决策和行为。

## 当前世界状态
{world_state}

## 推演情境
{scenario}

## 推演要求
请模拟每个核心角色在当前情境下的反应。每个角色必须基于自己的性格、动机和当前处境做决策，不要OOC。

严格输出 JSON：
{{
  "rounds": [
    {{
      "round_number": 1,
      "situation": "当前情境描述",
      "character_simulations": [
        {{
          "character_name": "角色名",
          "decision": "该角色做出的关键决策",
          "reasoning": "决策推理过程（必须基于性格和动机）",
          "emotional_state": "当前情绪状态",
          "next_action": "下一步会做什么",
          "dialogue_preview": "该角色可能说的一句话（带语气）"
        }}
      ],
      "outcome": "所有角色行动后的结果"
    }}
  ],
  "climax": "推演的高潮/转折点",
  "unresolved_tensions": ["推演后仍未解决的矛盾/张力"]
}}

要求：
- 模拟 2-3 轮，每轮角色基于上一轮的结果做新决策
- 角色之间要有互动和碰撞，不要各自独立
- 决策必须有因果链，不能跳跃
- 输出纯JSON"""


async def simulate_characters(
    snapshot: WorldSnapshot,
    scenario: str,
    cfg: TextModelConfig,
    story_id: int | None = None,
) -> dict:
    """角色推演模拟：让角色自主决策，碰撞产生情节。"""
    world_text = _format_world_state(snapshot)

    # 如果有图谱，补充角色关系细节
    if story_id is not None:
        try:
            from app.services.novel_graph_service import search_graph

            async def _safe_search(query: str) -> str:
                try:
                    r = await search_graph(story_id, query, num_results=5)
                    return "\n".join(e.get("fact", "") for e in r.get("edges", []) if e.get("fact"))
                except Exception:
                    return ""

            for char in snapshot.characters[:5]:
                searches = await asyncio.gather(
                    _safe_search(f"{char.name} 的关系 互动"),
                    _safe_search(f"{char.name} 经历 动机"),
                    return_exceptions=True,
                )
                for s in searches:
                    if isinstance(s, str) and s.strip():
                        char.relationships.append({"target": s[:100], "type": "图谱关系"})
        except Exception:
            pass

    messages = [
        {"role": "system", "content": _CHARACTER_SIM_PROMPT.format(world_state=world_text, scenario=scenario)},
        {"role": "user", "content": "请开始角色推演模拟。"},
    ]

    raw = await complete_chat(messages, cfg, timeout=180, max_tokens=4096)
    if not raw:
        raise UpstreamError("角色推演返回空内容")

    data = _extract_json(raw)
    rounds = []
    for r in data.get("rounds", []):
        sims = []
        for s in r.get("character_simulations", []):
            sims.append(CharacterSimulation(
                character_name=s.get("character_name", ""),
                decision=s.get("decision", ""),
                reasoning=s.get("reasoning", ""),
                emotional_state=s.get("emotional_state", ""),
                next_action=s.get("next_action", ""),
                dialogue_preview=s.get("dialogue_preview", ""),
            ))
        rounds.append(SimulationRound(
            round_number=r.get("round_number", 0),
            situation=r.get("situation", ""),
            character_simulations=sims,
            outcome=r.get("outcome", ""),
        ))

    result = SimulationResult(
        scenario=scenario, rounds=rounds,
        climax=data.get("climax", ""),
        unresolved_tensions=data.get("unresolved_tensions", []),
    )

    return {
        "scenario": result.scenario,
        "rounds": [
            {
                "round_number": r.round_number,
                "situation": r.situation,
                "character_simulations": [
                    {
                        "character_name": s.character_name,
                        "decision": s.decision,
                        "reasoning": s.reasoning,
                        "emotional_state": s.emotional_state,
                        "next_action": s.next_action,
                        "dialogue_preview": s.dialogue_preview,
                    }
                    for s in r.character_simulations
                ],
                "outcome": r.outcome,
            }
            for r in result.rounds
        ],
        "climax": result.climax,
        "unresolved_tensions": result.unresolved_tensions,
    }
