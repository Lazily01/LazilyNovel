"""角色访谈服务。

从 prediction_service.py 拆分出，负责 LLM 扮演角色回答问题，支持聊天历史累积记忆。
若角色已有丰富档案（MBTI/弧线/对话风格/关键台词），访谈使用档案而非基础字段。
"""
from __future__ import annotations

import asyncio

from app.exceptions import BadRequest, UpstreamError
from app.services.prediction_service import WorldSnapshot
from app.services.text_model import TextModelConfig, complete_chat

_INTERVIEW_PROMPT = """你现在需要扮演小说中的角色「{character_name}」接受采访。

## 角色设定
- 身份：{role_type}
- 性格：{personality}
- 核心动机：{motivation}
- 行为倾向：{behavior_tendency}
- 当前处境：{current_state}
- 与他人的关系：{relationships}
{enriched_section}
## 附加信息（来自知识图谱）
{extra_context}

## 规则
1. 你必须完全以「{character_name}」的视角回答，用第一人称
2. 回答必须符合你的性格、动机和当前处境
3. 你可以表达情绪，但不要脱离角色设定
4. 如果被问到你不应该知道的事情，以角色的方式回避
5. 保持角色特有的说话方式和语气
6. 回答要有深度，展现角色内心世界"""

_INTERVIEW_QUESTION_PROMPT = """记者问：{question}

请以「{character_name}」的身份回答。用第一人称，保持角色性格和语气。回答100-300字。"""


def _enriched_section(profile) -> str:
    """把丰富档案（MBTI/弧线/对话风格/台词）转成 prompt 片段。"""
    parts = []
    if getattr(profile, "mbti", ""):
        parts.append(f"- MBTI：{profile.mbti}")
    if getattr(profile, "arc", ""):
        parts.append(f"- 角色弧线：{profile.arc}")
    if getattr(profile, "dialogue_style", ""):
        parts.append(f"- 对话风格：{profile.dialogue_style}")
    if getattr(profile, "key_quotes", []):
        quotes = "；".join(profile.key_quotes[:3])
        parts.append(f"- 关键台词：{quotes}")
    if not parts:
        return ""
    return "\n".join(parts)


async def interview_character(
    character_name: str,
    question: str,
    snapshot: WorldSnapshot,
    cfg: TextModelConfig,
    story_id: int | None = None,
    chat_history: list[dict] | None = None,
) -> dict:
    """角色访谈：LLM 扮演角色回答问题，支持聊天历史累积记忆。"""
    # 找到目标角色
    target = None
    for c in snapshot.characters:
        if c.name == character_name or character_name in c.name:
            target = c
            break

    if not target:
        raise BadRequest(f"未找到角色「{character_name}」")

    # 丰富档案（MBTI/弧线/对话风格/台词）——存在则用于访谈，提升人设厚度
    enriched_section = ""
    try:
        from app.services.character_profile import enrich_character_profile

        profile = await enrich_character_profile(story_id or 0, target.name, target.role_type)
        enriched_section = _enriched_section(profile)
    except Exception:
        pass

    # 图谱补充上下文（借鉴 MiroFish：多路检索合并）
    extra_context = ""
    if story_id is not None:
        try:
            from app.services.novel_graph_service import search_graph

            async def _safe_search(query: str, n: int = 5) -> str:
                try:
                    results = await search_graph(story_id, query, num_results=n)
                    return "\n".join(
                        f"- {e.get('fact', '')}" for e in results.get("edges", []) if e.get("fact")
                    )
                except Exception:
                    return ""

            # 多路检索：关系 + 同类型角色 + 关键事件
            searches = await asyncio.gather(
                _safe_search(f"{character_name} 的关系 互动"),
                _safe_search(f"{character_name} 角色经历 事件"),
                _safe_search(f"{character_name} 所处的环境 地点"),
                return_exceptions=True,
            )
            context_parts: list[str] = []
            for s in searches:
                if isinstance(s, str) and s.strip():
                    context_parts.append(s)
            if context_parts:
                extra_context = "\n\n".join(context_parts[:3])
        except Exception:
            pass

    rels_text = "、".join(
        f"{r.get('target', '?')}({r.get('type', '?')})" for r in target.relationships
    )

    system_prompt = _INTERVIEW_PROMPT.format(
        character_name=target.name,
        role_type=target.role_type,
        personality=target.personality,
        motivation=target.motivation,
        behavior_tendency=target.behavior_tendency,
        current_state=target.current_state,
        relationships=rels_text or "暂无",
        enriched_section=("## 深入角色档案\n" + enriched_section) if enriched_section else "",
        extra_context=extra_context or "暂无",
    )

    user_prompt = _INTERVIEW_QUESTION_PROMPT.format(question=question, character_name=target.name)

    messages = [{"role": "system", "content": system_prompt}]
    if chat_history:
        for h in chat_history[-20:]:
            role = h.get("role", "user")
            content = h.get("content", "")
            if content:
                messages.append({"role": role, "content": content})
    messages.append({"role": "user", "content": user_prompt})

    answer = await complete_chat(messages, cfg, timeout=60, max_tokens=1024)
    if not answer:
        raise UpstreamError("角色访谈返回空内容")

    return {"character_name": target.name, "question": question, "answer": answer.strip()}
