"""对话结论沉淀：从最新一轮对话提取「新确认的设定/共识」追加到会话摘要。

产品定位（记忆闭环）：
- 作者在对话里敲定的东西（"主角性格定为隐忍型""玉佩是伏笔"）应被 AI 记住
- 每轮回复后后台任务执行：把「本轮新确认的设定」追加到 ai_conversations.summary
- 下次对话时 summary 注入 system prompt——AI 跨轮记得，用户无感
- 不写图谱（避免污染结构化知识），只做会话级记忆；上限防无限增长
"""
from __future__ import annotations

from app.core.logging import get_logger

logger = get_logger("services.conversation_summary")

_SUMMARY_PROMPT = """你是小说写作助手。阅读下面这段对话，提取其中「新确认的写作设定或共识」——
比如角色性格/动机的敲定、情节走向的决定、伏笔的设计、世界观设定等。
要求：
1. 只提取对话中明确达成一致的内容，不确定的不要写
2. 用简洁的要点列出，每条一行，不要序号
3. 如果没有新设定，输出「无」
4. 不要输出其他内容

对话：
{conversation}"""

# 摘要单次提取的最大字符数
SUMMARY_APPEND_MAX = 600
# 摘要总量上限（超出后截断最旧部分）
SUMMARY_TOTAL_MAX = 4000


async def append_conversation_summary(
    *,
    conversation_id: int,
    recent_messages: list[dict],
    cfg,
) -> str | None:
    """提取本轮对话的新设定，追加到会话 summary。返回新追加的内容（失败返回 None）。"""
    if not recent_messages:
        return None
    try:
        from app.services.text_model import complete_chat

        conversation_text = "\n".join(
            f"{'用户' if m.get('role') == 'user' else '助手'}：{str(m.get('content') or '')[:400]}"
            for m in recent_messages[-6:]
        )
        raw = await complete_chat(
            [{"role": "user", "content": _SUMMARY_PROMPT.format(conversation=conversation_text)}],
            cfg,
            timeout=30,
            max_tokens=300,
        )
        extracted = (raw or "").strip()
        if not extracted or extracted in ("无", "无。", "无."):
            return None

        from app.core.database import SessionLocal
        from app.models.ai_conversation import AiConversation

        with SessionLocal() as db:
            conv = db.get(AiConversation, conversation_id)
            if not conv:
                return None
            lines = [ln.strip() for ln in extracted.splitlines() if ln.strip()]
            new_block = "\n".join(lines)[:SUMMARY_APPEND_MAX]
            old = (conv.summary or "").strip()
            if old:
                # M8：截断最旧部分（保留最新），原 [:MAX] 保留的是旧内容、丢的是新内容，与注释相反
                merged = f"{old}\n{new_block}"[-SUMMARY_TOTAL_MAX:]
            else:
                merged = new_block
            conv.summary = merged
            db.commit()
        return new_block
    except Exception as exc:
        logger.debug("对话摘要沉淀失败 conv=%s: %s", conversation_id, exc)
        return None


def format_summary_for_prompt(summary: str | None) -> str:
    """把 summary 转成 prompt 片段（无摘要时返回空串）。"""
    if not summary or not summary.strip():
        return ""
    return f"\n\n【此前对话中已敲定的设定（作者与你确认过的，回答时要遵守）】\n{summary.strip()[:SUMMARY_TOTAL_MAX]}"
