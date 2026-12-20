"""建书访谈路由：/api/stories/interview/turn

挂在 stories 路由包下，但**必须在 crud 之前注册** —— 否则
/api/stories/{story_id} 之类的参数路由会把 /interview 吃掉。

端点本身不落库：访谈是建书之前的临时上下文，作者取消就当没发生，
不产生草稿书、不产生会话记录、不触发任何后台任务。
"""

from __future__ import annotations

from fastapi import Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.deps import get_current_user, get_db, get_text_config_for_task
from app.models.task_model import TASK_AGENT
from app.routers._sse import sse_event, sse_response
from app.services import story_interview
from app.services.text_model import complete_chat, stream_with_system
from shared.models.user import User

from app.routers.stories._router import logger, router


class InterviewTagsIn(BaseModel):
    title: str = ""
    description: str = ""
    genre: str = ""
    era: str = ""
    plots: list[str] = Field(default_factory=list)
    moods: list[str] = Field(default_factory=list)
    length_type: str = "long"
    perspective: str = "third"
    audience: str = "all"


class InterviewTurnIn(BaseModel):
    tags: InterviewTagsIn = Field(default_factory=InterviewTagsIn)
    # 前端持有的完整访谈历史（含懒懒自己的回复），后端不存
    history: list[dict[str, str]] = Field(default_factory=list)
    message: str = ""
    stage: str = "idea"
    # 已经落定的字段，每轮回灌给模型防止它重复问
    settled: dict[str, str] = Field(default_factory=dict)


class InterviewOptionOut(BaseModel):
    text: str
    hint: str = ""


class InterviewTurnOut(BaseModel):
    reply: str
    options: list[InterviewOptionOut] = Field(default_factory=list)
    stage: str = "idea"
    bible_patch: dict[str, str] = Field(default_factory=dict)
    # 还差哪些字段才算攒够（前端据此显示「还差 2 项」）
    missing: list[str] = Field(default_factory=list)
    done: bool = False


@router.post("/interview/turn", response_model=InterviewTurnOut)
async def interview_turn(
    body: InterviewTurnIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """访谈一轮：作者说一句（或选一个选项），懒懒回一句 + 给下一组选项。

    结构性错误（模型不可用）照常抛出，让前端能显示"这一轮没接上、重试"，
    而不是假装成功返回一句空话。
    """
    cfg = get_text_config_for_task(user, db, TASK_AGENT)
    messages = story_interview.build_messages(
        tags=body.tags.model_dump(),
        history=body.history,
        message=body.message,
        stage=body.stage,
        settled=body.settled,
    )

    raw = await complete_chat(
        messages,
        cfg,
        timeout=90,
        max_tokens=1200,
        response_format={"type": "json_object"},
        disable_reasoning=True,
    )
    parsed = story_interview.parse_reply(raw)
    settled = {k: v for k, v in (body.settled or {}).items() if v}
    settled.update(parsed["bible_patch"])
    final = story_interview.finalize_turn(
        parsed,
        settled,
        force_done=story_interview.should_force_done(body.history, body.message),
    )

    logger.info(
        "访谈一轮 user=%s stage=%s patch=%s missing=%s done=%s",
        user.id, final["stage"], list(parsed["bible_patch"]), final["missing"], final["done"],
    )

    return InterviewTurnOut(**final)


@router.post("/interview/stream")
async def interview_stream(
    body: InterviewTurnIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """访谈流式版：reply 逐字推给前端，选项/圣经补丁在 done 事件里一次给全。

    模型输出仍是 JSON（response_format=json_object），服务端从还没写完的
    JSON 里提取 reply 字段推流；解析失败时前端仍能在 done 事件拿到完整结果。
    """
    cfg = get_text_config_for_task(user, db, TASK_AGENT)
    messages = story_interview.build_messages(
        tags=body.tags.model_dump(),
        history=body.history,
        message=body.message,
        stage=body.stage,
        settled=body.settled,
    )
    system_prompt = messages[0]["content"]
    chat_messages = messages[1:]

    async def gen():
        parts: list[str] = []
        streamed = ""
        async for chunk in stream_with_system(
            chat_messages,
            cfg,
            system_prompt=system_prompt,
            timeout=90,
            max_tokens=1200,
            disable_reasoning=True,
            response_format={"type": "json_object"},
        ):
            parts.append(chunk)
            reply = story_interview.extract_streaming_reply("".join(parts))
            if reply and reply != streamed:
                streamed = reply
                yield sse_event("reply", reply)

        raw = "".join(parts)
        parsed = story_interview.parse_reply(raw)
        settled = {k: v for k, v in (body.settled or {}).items() if v}
        settled.update(parsed["bible_patch"])
        final = story_interview.finalize_turn(
            parsed,
            settled,
            force_done=story_interview.should_force_done(body.history, body.message),
        )

        logger.info(
            "访谈流式一轮 user=%s stage=%s patch=%s missing=%s done=%s",
            user.id, final["stage"], list(parsed["bible_patch"]), final["missing"], final["done"],
        )
        yield sse_event("done", final)

    return sse_response(gen())
