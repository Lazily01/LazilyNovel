"""AI 对话发消息（SSE 流式 agent）端到端测试。

用一个本地 mock LLM 服务（OpenAI 兼容流式 /chat/completions），
直接调用 send_message（同一事件循环内），收 SSE 事件（thinking/tool/delta/done），
并验证消息落库与历史复用。

不用 TestClient：其 portal 事件循环与 pydantic-ai 的 httpx client 绑定循环
不兼容（RuntimeError: bound to a different event loop），
直接 async 调用在同一 loop 内最稳定。
"""
from __future__ import annotations

import json
import os
import threading
import asyncio
import uuid
from http.server import BaseHTTPRequestHandler, HTTPServer

os.environ["DATABASE_URL"] = "sqlite:////tmp/lazilynovel_chat_e2e.db"

import pytest  # noqa: E402

from app.core.database import Base, SessionLocal  # noqa: E402
from app.core.security import encrypt_secret  # noqa: E402
from shared.models.llm_endpoint import LLMEndpoint, LLMEndpointKind  # noqa: E402
from shared.models.user import User  # noqa: E402

pytestmark = pytest.mark.asyncio

# 记录 mock 收到的所有请求体（供历史断言）
CAPTURED_REQUESTS: list[dict] = []


class MockLLMHandler(BaseHTTPRequestHandler):
    """第一个带 tools 的请求返回工具调用；其余请求返回纯文本。"""

    first_tool_request_served = False
    blocked_tool_entered: threading.Event | None = None
    blocked_tool_release: threading.Event | None = None

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(length) or b"{}")
        CAPTURED_REQUESTS.append(body)
        has_tools = bool(body.get("tools"))
        if has_tools and MockLLMHandler.blocked_tool_release is not None:
            if MockLLMHandler.blocked_tool_entered is not None:
                MockLLMHandler.blocked_tool_entered.set()
            MockLLMHandler.blocked_tool_release.wait(timeout=30)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        if has_tools and not MockLLMHandler.first_tool_request_served:
            MockLLMHandler.first_tool_request_served = True
            tool_chunk = {
                "choices": [{
                    "delta": {
                        "role": "assistant",
                        "tool_calls": [{
                            "index": 0,
                            "id": "call_1",
                            "type": "function",
                            "function": {"name": "search_character", "arguments": json.dumps({"name": "张三"}, ensure_ascii=False)},
                        }]
                    }
                }]
            }
            self.wfile.write(f"data: {json.dumps(tool_chunk, ensure_ascii=False)}\n\n".encode())
        else:
            for token in ["你", "好", "！"]:
                chunk = {"choices": [{"delta": {"role": "assistant", "content": token}}]}
                self.wfile.write(f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n".encode())
        self.wfile.write(b"data: [DONE]\n\n")

    def log_message(self, *args):
        pass


@pytest.fixture(scope="module", autouse=True)
def mock_llm_server():
    server = HTTPServer(("127.0.0.1", 0), MockLLMHandler)
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{port}"
    server.shutdown()


@pytest.fixture(autouse=True)
async def _db(mock_llm_server, monkeypatch, tmp_path):
    from sqlalchemy import create_engine

    from app.core import database
    from app.core.background import drain_background_tasks
    from app.services import memory_facts
    from app.services.conversation_tools import retrieval

    async def empty_list(*args, **kwargs):
        return []

    async def empty_world(*args, **kwargs):
        return {}

    async def empty_value(*args, **kwargs):
        return None

    async def empty_text(*args, **kwargs):
        return ""

    monkeypatch.setattr(memory_facts, "get_all_characters", empty_list)
    monkeypatch.setattr(memory_facts, "get_foreshadowing", empty_list)
    monkeypatch.setattr(memory_facts, "get_story_world_state", empty_world)
    monkeypatch.setattr(memory_facts, "get_character_profile", empty_value)
    monkeypatch.setattr(memory_facts, "get_active_extraction", empty_value)
    monkeypatch.setattr(retrieval, "_semantic_entities", empty_text)
    monkeypatch.setattr(retrieval, "_semantic_chapters", empty_text)

    # 全局 conftest 的内存 SQLite 使用 StaticPool 单连接；后台对话会并发
    # asyncio.to_thread 写快照，单连接跨线程会互相回滚事务。此处用独立文件库，
    # 才能验证真正的多连接生命周期，而不是偶然通过。
    original_engine = database.engine
    test_engine = create_engine(
        f"sqlite:///{tmp_path / 'conversation-e2e.db'}",
        connect_args={"check_same_thread": False},
    )
    monkeypatch.setattr(database, "engine", test_engine)
    SessionLocal.configure(bind=test_engine)

    MockLLMHandler.first_tool_request_served = False
    MockLLMHandler.blocked_tool_entered = None
    MockLLMHandler.blocked_tool_release = None
    CAPTURED_REQUESTS.clear()
    Base.metadata.create_all(test_engine)
    db = SessionLocal()
    try:
        if not db.query(User).first():
            db.add(User(id=1, username="admin", nickname="admin", password_hash="x"))
        if not db.query(LLMEndpoint).first():
            db.add(LLMEndpoint(
                user_id=1,
                name="mock-llm",
                kind=LLMEndpointKind.text,
                base_url=mock_llm_server,
                model="mock-model",
                api_key_enc=encrypt_secret("test-key"),
                is_active=True,
            ))
        db.commit()
    finally:
        db.close()
    yield
    await drain_background_tasks()
    Base.metadata.drop_all(test_engine)
    test_engine.dispose()
    SessionLocal.configure(bind=original_engine)


async def _create_story_and_conv():
    """直接操作 DB 建 story + conversation（绕过 TestClient）。"""
    from app.models.ai_conversation import AiConversation
    from shared.models.story import Story

    db = SessionLocal()
    try:
        story = Story(user_id=1, title="对话E2E")
        db.add(story)
        db.flush()
        conv = AiConversation(user_id=1, story_id=story.id, title="新对话")
        db.add(conv)
        db.commit()
        return story.id, conv.id
    finally:
        db.close()


async def test_delete_conversation_rejects_active_turn():
    from app.exceptions import Conflict
    from app.routers.ai_conversations import delete_conversation
    from app.services.conversation_turns import create_turn

    _story_id, conv_id = await _create_story_and_conv()
    create_turn(
        conversation_id=conv_id, user_id=1, request_id=str(uuid.uuid4()),
        content="继续写", quote=None, chapter_context=None,
    )
    with SessionLocal() as db:
        user = db.get(User, 1)
        with pytest.raises(Conflict, match="仍在生成"):
            delete_conversation(conv_id, db=db, user=user)


async def test_unchanged_turn_snapshot_returns_no_body():
    from app.routers.conversation_turns import get_turn
    from app.services.conversation_turns import create_turn

    _story_id, conv_id = await _create_story_and_conv()
    turn, _created = create_turn(
        conversation_id=conv_id, user_id=1, request_id=str(uuid.uuid4()),
        content="继续写", quote=None, chapter_context=None,
    )
    with SessionLocal() as db:
        user = db.get(User, 1)
        unchanged = get_turn(turn.id, since=turn.updated_at.isoformat(), user=user)
    assert unchanged.status_code == 204
    assert unchanged.body == b""


async def _send(cid: int, content: str) -> str:
    """调用 send_message 路由函数，收集 SSE 事件文本。"""
    from app.routers.ai_conversations import ChatSendIn, send_message

    body = ChatSendIn(content=content)
    db = SessionLocal()
    try:
        response = await send_message(cid, body, db=db, user=db.get(User, 1))
    finally:
        db.close()
    # 消费生成器，收集事件
    events = []
    async for ev in response.body_iterator:
        events.append(ev)
    return "\n".join(str(e) for e in events)


async def test_send_message_streams_events():
    """发消息 → SSE 事件流（thinking/tool/delta/done）+ 消息落库。"""
    story_id, cid = await _create_story_and_conv()
    body = await _send(cid, "你好呢")

    assert "thinking" in body
    assert "tool" in body  # 工具调用事件
    assert "delta" in body  # 流式文本
    assert "done" in body

    # 消息已落库：1 user + 1 assistant
    from app.models.ai_conversation import AiMessage

    db = SessionLocal()
    try:
        msgs = (
            db.query(AiMessage)
            .filter(AiMessage.conversation_id == cid)
            .order_by(AiMessage.id)
            .all()
        )
        assert len(msgs) == 2
        assert msgs[0].role == "user" and msgs[0].content == "你好呢"
        assert msgs[1].role == "assistant"
        assert any(ch in msgs[1].content for ch in "你好！")
    finally:
        db.close()


async def test_rewrite_length_refusal_does_not_emit_write_artifact(monkeypatch):
    from app.services import agent_base

    async def rejected_agent(*_args, **_kwargs):
        yield {
            "type": "tool_result", "name": "rewrite_chapter", "failed": True,
            "content": "⚠ 重写失败：第3章候选正文 1657 字，要求 1500～1600 字；未写入。",
        }
        yield {"type": "done", "answer": ""}

    monkeypatch.setattr(agent_base, "stream_agent", rejected_agent)
    _, cid = await _create_story_and_conv()
    body = await _send(cid, "仅修订第3章，目标1500—1600字")
    assert '"status": "failed"' in body
    assert '"action": "rewrite"' not in body
    assert '"chapter_id"' not in body
    assert "1657 字，要求 1500～1600 字" in body
    assert "正文已写入作品" not in body


async def test_successful_write_final_message_uses_receipt_not_agent_invented_summary(monkeypatch):
    from app.services import agent_base
    from app.models.ai_conversation import AiMessage

    receipt = "已写完第3章（2696 字）。事实同步已排入后台，尚未确认完成。"

    async def writing_agent(*_args, **_kwargs):
        yield {"type": "tool_result", "name": "write_chapter", "failed": False, "content": receipt}
        yield {"type": "tool_result", "name": "rewrite_chapter", "failed": True, "content": "修订未写入"}
        yield {"type": "delta", "text": "虚构收尾：主角已到未出现在正文的仓库，同步已经完成。"}
        yield {"type": "done", "answer": "虚构收尾：主角已到未出现在正文的仓库，同步已经完成。"}

    monkeypatch.setattr(agent_base, "stream_agent", writing_agent)
    _, cid = await _create_story_and_conv()
    await _send(cid, "请写第3章")
    with SessionLocal() as db:
        reply = db.query(AiMessage).filter_by(conversation_id=cid, role="assistant").one().content
    assert receipt in reply
    assert "仓库" not in reply and "同步已经完成" not in reply
    assert "修订未写入" in reply


async def test_editor_context_is_not_presented_as_saved_chapter(monkeypatch):
    from app.routers import ai_conversations
    from app.services import agent_base

    _, cid = await _create_story_and_conv()
    captured = {}
    original = agent_base.create_agent

    def capture_agent(*args, **kwargs):
        captured["instructions"] = kwargs["instructions"]
        return original(*args, **kwargs)

    monkeypatch.setattr(agent_base, "create_agent", capture_agent)
    with SessionLocal() as db:
        response = await ai_conversations.send_message(
            cid,
            ai_conversations.ChatSendIn(content="核对第1章和第4章", chapter_context="编辑器快照"),
            db=db, user=db.get(User, 1),
        )
    async for _event in response.body_iterator:
        pass

    prompt = captured["instructions"]
    assert "编辑器自动附带的当前章节快照" in prompt
    assert "不能证明已保存到数据库" in prompt
    assert "必须用 search_chapter_content 读取" in prompt


async def test_chat_usage_scope_is_story_level_when_multiple_chapters_are_referenced():
    from app.routers.ai_conversations import _usage_scope_for_chat

    story_id, _ = await _create_story_and_conv()
    with SessionLocal() as db:
        multi = _usage_scope_for_chat(story_id, "只读核对第1章和第4章", db)
        general = _usage_scope_for_chat(story_id, "聊聊人物关系", db)
        next_chapter = _usage_scope_for_chat(story_id, "写下一章", db)
    assert multi.story_id == general.story_id == next_chapter.story_id == story_id
    assert multi.chapter_number is None
    assert general.chapter_number is None
    assert next_chapter.chapter_number == 1


async def test_conversation_title_model_usage_has_story_scope(monkeypatch):
    from app.routers import ai_conversations
    from app.services.usage_tracker import usage_scope_ctx

    story_id, cid = await _create_story_and_conv()
    scopes = []
    called = asyncio.Event()

    async def fake_title(*_args, **_kwargs):
        scopes.append(usage_scope_ctx.get())
        called.set()
        return "测试标题"

    monkeypatch.setattr(ai_conversations, "complete_chat", fake_title)
    await _send(cid, "只读不改，请总结作品类型")
    await asyncio.wait_for(called.wait(), timeout=3)
    assert scopes[0].story_id == story_id
    assert scopes[0].purpose == "conversation_title"


async def _wait_turn(turn_id: int):
    from app.services.conversation_turns import TERMINAL, get_owned_turn

    for _ in range(120):
        turn = get_owned_turn(turn_id, 1)
        if turn.status in TERMINAL:
            return turn
        await asyncio.sleep(0.05)
    pytest.fail("后台对话任务未结束")


async def test_server_owned_turn_survives_lost_subscriber_and_deduplicates():
    """只接收任务 ID、不消费 SSE，模型仍完成；同一请求 ID 不能重复写消息。"""
    from app.models.ai_conversation import AiMessage
    from app.routers.conversation_turns import TurnCreateIn, start_turn

    _, cid = await _create_story_and_conv()
    body = TurnCreateIn(content="你好呢", request_id=uuid.uuid4())
    with SessionLocal() as db:
        user = db.get(User, 1)
        first = await start_turn(cid, body, db=db, user=user)
        duplicate = await start_turn(cid, body, db=db, user=user)
    assert first["id"] == duplicate["id"]

    finished = await _wait_turn(first["id"])
    assert finished.status == "succeeded"
    with SessionLocal() as db:
        rows = db.query(AiMessage).filter_by(conversation_id=cid).order_by(AiMessage.id).all()
        assert [row.role for row in rows] == ["user", "assistant"]
        assert "你好" in finished.reply


async def test_server_owned_turn_passes_write_fence_to_agent_tools(monkeypatch):
    from app.routers.conversation_turns import TurnCreateIn, start_turn
    from app.services import agent_base
    from app.services.conversation_turns import current_turn_id

    seen: list[tuple[int | None, int | None]] = []

    async def inspect_agent(*_args, **kwargs):
        seen.append((kwargs["deps"].turn_id, current_turn_id.get()))
        yield {"type": "done", "answer": "完成"}

    monkeypatch.setattr(agent_base, "stream_agent", inspect_agent)
    _, cid = await _create_story_and_conv()
    with SessionLocal() as db:
        accepted = await start_turn(
            cid, TurnCreateIn(content="检查", request_id=uuid.uuid4()),
            db=db, user=db.get(User, 1),
        )
    finished = await _wait_turn(accepted["id"])
    assert finished.status == "succeeded"
    assert seen == [(accepted["id"], accepted["id"])]


async def test_idempotent_turn_rejects_a_changed_chapter_boundary(monkeypatch):
    from app.exceptions import Conflict
    from app.routers.conversation_turns import TurnCreateIn, start_turn
    from app.services import conversation_turns
    from shared.models.chapter import Chapter

    monkeypatch.setattr(conversation_turns, "launch_turn", lambda _turn_id: None)
    story_id, cid = await _create_story_and_conv()
    request_id = uuid.uuid4()
    with SessionLocal() as db:
        db.add_all([Chapter(story_id=story_id, chapter_number=n, title=f"第{n}章") for n in (1, 2)])
        db.commit()
        user = db.get(User, 1)
        original = TurnCreateIn(content="核对人物", request_id=request_id, chapter_number=1)
        first = await start_turn(cid, original, db=db, user=user)
        duplicate = await start_turn(cid, original, db=db, user=user)
        assert duplicate["id"] == first["id"]
        with pytest.raises(Conflict, match="相同请求 ID 的内容不一致"):
            await start_turn(cid, TurnCreateIn(
                content="核对人物", request_id=request_id, chapter_number=2,
            ), db=db, user=user)
    assert conversation_turns.get_owned_turn(first["id"], 1).chapter_number == 1


async def test_persisted_turn_restores_chapter_and_selected_model_when_worker_starts_later(monkeypatch, mock_llm_server):
    from app.models.ai_conversation import AiConversation
    from app.routers.conversation_turns import TurnCreateIn, start_turn
    from app.services import agent_base, conversation_turns, memory_inject
    from shared.models.chapter import Chapter

    monkeypatch.setattr(conversation_turns, "launch_turn", lambda _turn_id: None)
    seen = []

    async def inspect_agent(*_args, **kwargs):
        deps = kwargs["deps"]
        seen.append((deps.chapter_end, deps.cfg.model, deps.user_message))
        yield {"type": "done", "answer": "已核对"}

    async def inspect_memory(_message, _story_id, **kwargs):
        seen.append(("memory", kwargs["chapter_end"]))
        return ""

    monkeypatch.setattr(agent_base, "stream_agent", inspect_agent)
    monkeypatch.setattr(memory_inject, "build_memory_injection", inspect_memory)
    story_id, cid = await _create_story_and_conv()
    with SessionLocal() as db:
        db.get(AiConversation, cid).title = "已命名"
        db.add(Chapter(story_id=story_id, chapter_number=3, title="第三章"))
        chosen = LLMEndpoint(
            user_id=1, name="selected", kind=LLMEndpointKind.text,
            base_url=mock_llm_server, model="selected-model",
            api_key_enc=encrypt_secret("test-key"), is_active=False,
        )
        db.add(chosen)
        db.commit()
        selected_id = chosen.id
        first = await start_turn(cid, TurnCreateIn(
            content="只读核对人物", request_id=uuid.uuid4(),
            chapter_number=3, endpoint_id=selected_id,
        ), db=db, user=db.get(User, 1))
        db.query(LLMEndpoint).filter(LLMEndpoint.id != selected_id).update({"model": "changed-default-model"})
        db.commit()
    # 模拟新 worker 仅从已落库的 turn_id 取回请求，不能借用浏览器当前选择。
    await conversation_turns.run_turn(first["id"])
    restored = conversation_turns.get_owned_turn(first["id"], 1)
    assert restored.chapter_number == 3
    assert restored.endpoint_id == selected_id
    assert restored.status == "succeeded"
    assert seen == [("memory", 3), (3, "selected-model", "只读核对人物")]


async def test_every_automatic_roster_injection_obeys_current_chapter(monkeypatch):
    from app.routers import ai_conversations
    from app.services import agent_base, memory_facts, memory_inject

    captured = {}
    reads = []
    original = agent_base.create_agent

    def capture_agent(*args, **kwargs):
        captured["instructions"] = kwargs["instructions"]
        return original(*args, **kwargs)

    async def fake_world(_story_id, **kwargs):
        reads.append(kwargs)
        bounded = kwargs.get("chapter_end") == 3 and kwargs.get("include_planned_foreshadowing") is False
        return {
            "characters": [{"name": "当前人物" if bounded else "未来人物_第9章", "summary": "身份"}],
            "foreshadowing": [{"name": "当前伏笔" if bounded else "未来伏笔_第9章", "summary": "线索"}],
        }

    async def fake_characters(_story_id, **kwargs):
        return (await fake_world(_story_id, **kwargs))["characters"]

    async def fake_foreshadowing(_story_id, **kwargs):
        return (await fake_world(_story_id, **kwargs))["foreshadowing"]

    async def no_injection(*_args, **_kwargs):
        return ""

    async def finished_agent(*_args, **_kwargs):
        yield {"type": "done", "answer": "完成"}

    monkeypatch.setattr(agent_base, "create_agent", capture_agent)
    monkeypatch.setattr(agent_base, "stream_agent", finished_agent)
    monkeypatch.setattr(memory_facts, "get_story_world_state", fake_world)
    monkeypatch.setattr(memory_facts, "get_all_characters", fake_characters)
    monkeypatch.setattr(memory_facts, "get_foreshadowing", fake_foreshadowing)
    monkeypatch.setattr(memory_inject, "build_memory_injection", no_injection)
    _, cid = await _create_story_and_conv()
    with SessionLocal() as db:
        response = await ai_conversations.send_message(
            cid, ai_conversations.ChatSendIn(content="聊聊人物与伏笔", chapter_number=3),
            db=db, user=db.get(User, 1),
        )
    async for _event in response.body_iterator:
        pass
    assert "当前人物" in captured["instructions"]
    assert "当前伏笔" in captured["instructions"]
    assert "未来人物_第9章" not in captured["instructions"]
    assert "未来伏笔_第9章" not in captured["instructions"]
    assert all(read.get("chapter_end") == 3 for read in reads)


async def test_server_owned_turn_rejects_parallel_send_and_supports_stop(monkeypatch):
    from app.exceptions import Conflict
    from app.models.ai_conversation import AiMessage
    from app.routers.conversation_turns import TurnCreateIn, start_turn, stop_turn
    from app.services import agent_base

    entered = asyncio.Event()

    async def slow_agent(*_args, **_kwargs):
        yield {"type": "tool_start", "name": "write_chapter", "args": "chapter_number=2"}
        entered.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(agent_base, "stream_agent", slow_agent)
    _, cid = await _create_story_and_conv()
    with SessionLocal() as db:
        user = db.get(User, 1)
        first = await start_turn(
            cid, TurnCreateIn(content="写第2章", request_id=uuid.uuid4()),
            db=db, user=user,
        )
    await asyncio.wait_for(entered.wait(), timeout=3)
    with SessionLocal() as db:
        with pytest.raises(Conflict):
            await start_turn(
                cid, TurnCreateIn(content="再写一章", request_id=uuid.uuid4()),
                db=db, user=db.get(User, 1),
            )
        stop_turn(first["id"], user=db.get(User, 1))

    finished = await _wait_turn(first["id"])
    assert finished.status == "cancelled"
    with SessionLocal() as db:
        rows = db.query(AiMessage).filter_by(conversation_id=cid).order_by(AiMessage.id).all()
        assert [row.role for row in rows] == ["user", "assistant"]
        assert "已中断" in rows[-1].content


async def test_running_turn_stops_when_stop_request_hits_another_worker(monkeypatch):
    """跨 worker 没有本地 Task 可取消时，也要通过 DB 停止标记收尾。"""
    from app.routers.conversation_turns import TurnCreateIn, start_turn, stop_turn
    from app.services import agent_base, conversation_turns

    entered = asyncio.Event()

    async def slow_agent(*_args, **_kwargs):
        entered.set()
        await asyncio.Event().wait()
        yield {"type": "done", "answer": "不应完成"}

    monkeypatch.setattr(agent_base, "stream_agent", slow_agent)
    monkeypatch.setattr(conversation_turns, "HEARTBEAT_SECONDS", 0.05)
    monkeypatch.setattr(conversation_turns, "cancel_by_name", lambda _name: None)
    _, cid = await _create_story_and_conv()
    with SessionLocal() as db:
        user = db.get(User, 1)
        turn = await start_turn(
            cid, TurnCreateIn(content="只读核查", request_id=uuid.uuid4()),
            db=db, user=user,
        )
    await asyncio.wait_for(entered.wait(), timeout=3)
    with SessionLocal() as db:
        stop_turn(turn["id"], user=db.get(User, 1))

    finished = await _wait_turn(turn["id"])
    assert finished.status == "cancelled"
    assert finished.stop_requested is True


async def test_pending_turn_can_stop_before_worker_starts(monkeypatch):
    from app.routers.conversation_turns import TurnCreateIn, start_turn, stop_turn
    from app.services import conversation_turns

    monkeypatch.setattr(conversation_turns, "launch_turn", lambda _turn_id: None)
    _, cid = await _create_story_and_conv()
    with SessionLocal() as db:
        user = db.get(User, 1)
        created = await start_turn(
            cid, TurnCreateIn(content="写第2章", request_id=uuid.uuid4()),
            db=db, user=user,
        )
        stopped = stop_turn(created["id"], user=user)
    assert stopped["status"] == "cancelled"


async def test_stopped_pending_turn_cannot_start_from_stale_worker_snapshot(monkeypatch):
    """跨 worker 停止竞态：旧快照不能在 DB 已取消后继续调用模型。"""
    from app.routers import ai_conversations
    from app.services import conversation_turns

    _, cid = await _create_story_and_conv()
    turn, _ = conversation_turns.create_turn(
        conversation_id=cid, user_id=1, request_id=str(uuid.uuid4()),
        content="写第2章", quote=None, chapter_context=None,
    )
    stale = conversation_turns._load_turn(turn.id)
    conversation_turns.request_stop(turn.id, 1)
    monkeypatch.setattr(conversation_turns, "_load_turn", lambda _turn_id: stale)
    calls = 0

    async def unexpected_send(*_args, **_kwargs):
        nonlocal calls
        calls += 1
        raise AssertionError("已取消轮次不应调用模型")

    monkeypatch.setattr(ai_conversations, "send_message", unexpected_send)
    await conversation_turns.run_turn(turn.id)

    assert calls == 0
    assert conversation_turns.get_owned_turn(turn.id, 1).status == "cancelled"


async def test_pending_turn_can_be_claimed_by_only_one_worker():
    from app.services import conversation_turns

    _, cid = await _create_story_and_conv()
    turn, _ = conversation_turns.create_turn(
        conversation_id=cid, user_id=1, request_id=str(uuid.uuid4()),
        content="只读核查", quote=None, chapter_context=None,
    )
    claims = await asyncio.gather(
        asyncio.to_thread(conversation_turns._claim_running, turn.id),
        asyncio.to_thread(conversation_turns._claim_running, turn.id),
    )
    assert sorted(claims) == [False, True]
    assert conversation_turns.get_owned_turn(turn.id, 1).status == "running"


async def test_server_owned_turn_preserves_failed_status_after_error_event(monkeypatch):
    from app.routers.conversation_turns import TurnCreateIn, start_turn
    from app.services import agent_base

    async def failed_agent(*_args, **_kwargs):
        yield {"type": "error", "message": "上游测试故障"}

    monkeypatch.setattr(agent_base, "stream_agent", failed_agent)
    _, cid = await _create_story_and_conv()
    with SessionLocal() as db:
        accepted = await start_turn(
            cid, TurnCreateIn(content="试写", request_id=uuid.uuid4()),
            db=db, user=db.get(User, 1),
        )

    finished = await _wait_turn(accepted["id"])
    assert finished.status == "failed"
    assert "上游测试故障" in (finished.error or "")


async def test_rejected_generated_draft_survives_worker_snapshot_and_latest_turn(monkeypatch):
    from app.routers.conversation_turns import latest_turn
    from app.services import agent_base, conversation_turns
    from shared.models.chapter import Chapter

    draft = "最终最佳生成稿，字数未达标但不能丢失。" * 40
    reason = "第4章生成稿字数=2800，要求3100~3500，未写入正文。已保留可恢复草稿。"
    continued = False

    async def rejected_agent(*_args, deps, **_kwargs):
        nonlocal continued
        deps.turn_retained_drafts[4] = draft
        deps.turn_draft_reasons[4] = reason
        yield {"type": "tool_start", "name": "write_chapter", "args": '{"chapter_number":4}'}
        yield {"type": "tool_result", "name": "write_chapter", "failed": True, "content": "检索失败：服务异常"}
        continued = True
        raise AssertionError("已有真实拒绝回执不该继续付费决策或虚报没有生成")

    monkeypatch.setattr(agent_base, "stream_agent", rejected_agent)
    story_id, cid = await _create_story_and_conv()
    turn, _ = conversation_turns.create_turn(
        conversation_id=cid, user_id=1, request_id=str(uuid.uuid4()),
        content="只写新第4章，不改前三章。", quote=None, chapter_context=None,
    )
    await conversation_turns.run_turn(turn.id)
    with SessionLocal() as db:
        snapshot = latest_turn(cid, user=db.get(User, 1), db=db)
        assert db.query(Chapter).filter_by(story_id=story_id).count() == 0
    assert snapshot["chapter_preview"] == draft
    failures = [event for event in snapshot["tool_events"] if event["status"] == "failed"]
    assert failures[0]["draft"] == {"chapter_number": 4, "text": draft, "reason": reason}
    assert failures[0]["message"] == reason
    assert "action" not in failures[0] and "chapter_id" not in failures[0]
    assert snapshot["reply"] == reason
    assert not continued


async def test_stale_turn_is_interrupted_without_replaying_a_write():
    import datetime

    from app.models.conversation_turn import ConversationTurn
    from app.services.conversation_turns import _utc_naive_now, create_turn, reap_stale_turns

    _, cid = await _create_story_and_conv()
    turn, created = create_turn(
        conversation_id=cid, user_id=1, request_id=str(uuid.uuid4()),
        content="写第2章", quote=None, chapter_context=None,
    )
    assert created
    with SessionLocal() as db:
        row = db.get(ConversationTurn, turn.id)
        row.updated_at = _utc_naive_now() - datetime.timedelta(minutes=2)
        db.commit()

    assert reap_stale_turns(older_than_seconds=30) == 1
    with SessionLocal() as db:
        row = db.get(ConversationTurn, turn.id)
        assert row.status == "interrupted"
        assert "先核对章节" in row.error


async def test_interrupted_turn_cannot_commit_chapter_after_worker_resumes():
    """旧 worker 心跳超时后即使恢复，也不能覆盖或新建章节。"""
    import datetime

    from shared.models.chapter import Chapter
    from app.models.conversation_turn import ConversationTurn
    from app.services.conversation_turns import _utc_naive_now, create_turn, reap_stale_turns
    from app.services.conversation_tools.writing._commit import commit_chapter_html

    story_id, cid = await _create_story_and_conv()
    turn, _ = create_turn(
        conversation_id=cid, user_id=1, request_id=str(uuid.uuid4()),
        content="写第2章", quote=None, chapter_context=None,
    )
    with SessionLocal() as db:
        row = db.get(ConversationTurn, turn.id)
        row.status = "running"
        row.updated_at = _utc_naive_now() - datetime.timedelta(minutes=2)
        db.commit()
    assert reap_stale_turns() == 1

    with pytest.raises(RuntimeError, match="对话任务已停止或中断"):
        commit_chapter_html(
            story_id=story_id, user_id=1, chapter_number=2,
            html="<p>不应写入的旧任务内容</p>", expected_content_version=0,
            turn_id=turn.id,
        )
    with SessionLocal() as db:
        assert db.query(Chapter).filter_by(story_id=story_id, chapter_number=2).first() is None


async def test_active_turn_can_commit_but_stop_request_fences_next_write():
    from shared.models.chapter import Chapter
    from app.services.conversation_turns import _claim_running, create_turn, request_stop
    from app.services.conversation_tools.writing._commit import commit_chapter_html

    story_id, cid = await _create_story_and_conv()
    turn, _ = create_turn(
        conversation_id=cid, user_id=1, request_id=str(uuid.uuid4()),
        content="写第2章", quote=None, chapter_context=None,
    )
    assert _claim_running(turn.id)
    commit_chapter_html(
        story_id=story_id, user_id=1, chapter_number=2,
        html="<p>合法写入</p>", expected_content_version=0, turn_id=turn.id,
    )
    request_stop(turn.id, 1)
    with pytest.raises(RuntimeError, match="对话任务已停止或中断"):
        commit_chapter_html(
            story_id=story_id, user_id=1, chapter_number=2,
            html="<p>停止后的覆盖</p>", expected_content_version=1,
            turn_id=turn.id,
        )
    with SessionLocal() as db:
        chapter = db.query(Chapter).filter_by(story_id=story_id, chapter_number=2).one()
        assert chapter.novel_content == "<p>合法写入</p>"


@pytest.mark.parametrize("tool_name", ["append", "rewrite", "create", "progress"])
async def test_interrupted_turn_cannot_use_other_writing_tools(tool_name):
    from pydantic_ai import RunContext
    from pydantic_ai.models.test import TestModel
    from pydantic_ai.usage import RunUsage

    from app.models.craft_doc import CraftDoc
    from app.models.conversation_turn import ConversationTurn
    from app.services.conversation_turns import create_turn
    from app.services.conversation_tools import _ConvDeps
    from app.services.conversation_tools.writing._commit import commit_chapter_html
    from app.services.conversation_tools.writing.tool_append import append_to_chapter
    from app.services.conversation_tools.writing.tool_create import create_chapter
    from app.services.conversation_tools.writing.tool_progress import update_progress
    from app.services.conversation_tools.writing.tool_rewrite import rewrite_chapter
    from shared.models.chapter import Chapter

    story_id, cid = await _create_story_and_conv()
    commit_chapter_html(
        story_id=story_id, user_id=1, chapter_number=1,
        html="<p>原文</p>", expected_content_version=0,
    )
    turn, _ = create_turn(
        conversation_id=cid, user_id=1, request_id=str(uuid.uuid4()),
        content="旧任务", quote=None, chapter_context=None,
    )
    with SessionLocal() as db:
        db.get(ConversationTurn, turn.id).status = "interrupted"
        db.commit()
    ctx = RunContext(
        deps=_ConvDeps(story_id=story_id, user_id=1, turn_id=turn.id, auto_sync=False),
        model=TestModel(), usage=RunUsage(),
    )
    calls = {
        "append": lambda: append_to_chapter(ctx, chapter_number=1, content="追加内容"),
        "rewrite": lambda: rewrite_chapter(ctx, chapter_number=1, content="新正文", base_version=1),
        "create": lambda: create_chapter(ctx, title="新章", content="新正文"),
        "progress": lambda: update_progress(ctx, summary="旧任务进度"),
    }
    with pytest.raises(RuntimeError, match="对话任务已停止或中断"):
        await calls[tool_name]()
    with SessionLocal() as db:
        chapters = db.query(Chapter).filter_by(story_id=story_id).all()
        assert len(chapters) == 1
        assert chapters[0].novel_content == "<p>原文</p>"
        assert db.query(CraftDoc).filter_by(story_id=story_id, kind="progress").count() == 0


async def test_killed_worker_turn_is_reaped_without_restart():
    """真正运行到模型流的 worker 被杀：回收中断，不重放消息或写作。"""
    import datetime
    import selectors
    import subprocess
    import sys
    from pathlib import Path

    from app.core import database
    from app.models.ai_conversation import AiMessage
    from app.models.conversation_turn import ConversationTurn
    from app.services.conversation_turns import _utc_naive_now, create_turn, reap_stale_turns

    _, cid = await _create_story_and_conv()
    turn, _ = create_turn(
        conversation_id=cid, user_id=1, request_id=str(uuid.uuid4()),
        content="写第2章", quote=None, chapter_context=None, chapter_number=2,
    )
    child_code = f"""
import asyncio
from app.services import agent_base
from app.services.conversation_turns import run_turn

async def slow_agent(*args, **kwargs):
    print("STREAM_ENTERED:" + str(kwargs["deps"].chapter_end), flush=True)
    await asyncio.Event().wait()
    yield {{"type": "done", "answer": "不应完成"}}

agent_base.stream_agent = slow_agent
asyncio.run(run_turn({turn.id}))
"""
    child = subprocess.Popen(
        [sys.executable, "-c", child_code],
        cwd=Path(__file__).resolve().parent.parent,
        env={**os.environ, "DATABASE_URL": str(database.engine.url)},
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        assert child.stdout is not None
        with selectors.DefaultSelector() as selector:
            selector.register(child.stdout, selectors.EVENT_READ)
            assert selector.select(timeout=15), "隔离子进程未进入模型流"
        assert child.stdout.readline().strip() == "STREAM_ENTERED:2"
        child.kill()  # 只杀本测试启动的精确子进程，模拟 worker 突然消失
        child.wait(timeout=5)
        with SessionLocal() as db:
            row = db.get(ConversationTurn, turn.id)
            assert row.status == "running"
            assert [m.role for m in db.query(AiMessage).filter_by(conversation_id=cid).all()] == ["user"]
            row.updated_at = _utc_naive_now() - datetime.timedelta(minutes=2)
            db.commit()
        assert reap_stale_turns() == 1
        with SessionLocal() as db:
            row = db.get(ConversationTurn, turn.id)
            assert row.status == "interrupted"
            assert row.chapter_number == 2
            assert "先核对章节" in row.error
            assert [m.role for m in db.query(AiMessage).filter_by(conversation_id=cid).all()] == ["user"]
    finally:
        if child.poll() is None:
            child.kill()
            child.wait(timeout=5)
        if child.stdout is not None:
            child.stdout.close()
        if child.stderr is not None:
            child.stderr.close()


async def test_full_api_process_kill_and_restart_preserves_interrupted_turn():
    """完整 FastAPI 进程在模型请求中被杀，重启后不得重放已接收轮次。"""
    import datetime
    import socket
    import subprocess
    import sys
    import tempfile
    import time
    from pathlib import Path

    import httpx

    from app.core import database
    from app.models.ai_conversation import AiMessage
    from app.models.conversation_turn import ConversationTurn
    from app.services.conversation_turns import _utc_naive_now

    _, cid = await _create_story_and_conv()
    entered = threading.Event()
    release = threading.Event()
    MockLLMHandler.blocked_tool_entered = entered
    MockLLMHandler.blocked_tool_release = release
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    base_url = f"http://127.0.0.1:{port}"
    request_id = str(uuid.uuid4())
    processes: list[subprocess.Popen[str]] = []
    logs = []

    def launch_api() -> subprocess.Popen[str]:
        log = tempfile.TemporaryFile(mode="w+t")
        logs.append(log)
        process = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port)],
            cwd=Path(__file__).resolve().parent.parent,
            env={
                **os.environ,
                "APP_ENV": "test",
                "DATABASE_URL": str(database.engine.url),
                "SELFCHECK_ENABLED": "0",
            },
            stdout=log,
            stderr=subprocess.STDOUT,
            text=True,
        )
        processes.append(process)
        return process

    def wait_ready(process: subprocess.Popen[str]) -> None:
        deadline = time.monotonic() + 15
        last_response = ""
        while time.monotonic() < deadline:
            if process.poll() is not None:
                log = logs[processes.index(process)]
                log.seek(0)
                output = log.read()
                pytest.fail(f"测试 API 进程提前退出: {output[-2000:]}")
            try:
                response = httpx.get(f"{base_url}/readyz", timeout=1)
                last_response = f"{response.status_code}: {response.text}"
                # 本隔离库是 SQLite：分析路由刻意不可用，/readyz 因而是 503；
                # 对话恢复只要求完整 API 启动、主库与存储可用。
                checks = response.json().get("checks", {})
                if checks.get("db") and checks.get("storage"):
                    return
            except httpx.RequestError:
                pass
            time.sleep(0.1)
        log = logs[processes.index(process)]
        log.flush()
        log.seek(0)
        output = log.read()
        pytest.fail(f"测试 API 进程未在 15 秒内就绪 ({last_response}): {output[:1200]} ... {output[-1200:]}")

    try:
        first = launch_api()
        wait_ready(first)
        accepted = httpx.post(
            f"{base_url}/api/conversations/{cid}/turns",
            json={"content": "只读核查第2章", "request_id": request_id},
            timeout=5,
        )
        assert accepted.status_code == 200, accepted.text
        turn_id = accepted.json()["id"]
        assert await asyncio.to_thread(entered.wait, 15), "模型流请求未开始"
        first.kill()  # 只杀本用例启动的 API 进程
        first.wait(timeout=5)
        release.set()
        with SessionLocal() as db:
            row = db.get(ConversationTurn, turn_id)
            assert row.status == "running"
            assert [m.role for m in db.query(AiMessage).filter_by(conversation_id=cid).all()] == ["user"]
            # 加速真实的 30 秒超时窗口；重启逻辑仍由完整 FastAPI lifespan 执行。
            row.updated_at = _utc_naive_now() - datetime.timedelta(minutes=2)
            db.commit()

        second = launch_api()
        wait_ready(second)
        recovered = httpx.get(f"{base_url}/api/conversation-turns/{turn_id}", timeout=5)
        assert recovered.status_code == 200, recovered.text
        assert recovered.json()["status"] == "interrupted"
        assert "先核对章节" in recovered.json()["error"]
        detail = httpx.get(f"{base_url}/api/conversations/{cid}", timeout=5)
        assert [m["role"] for m in detail.json()["messages"]] == ["user", "assistant"]
        assert "已中断" in detail.json()["messages"][-1]["content"]
        duplicate = httpx.post(
            f"{base_url}/api/conversations/{cid}/turns",
            json={"content": "只读核查第2章", "request_id": request_id},
            timeout=5,
        )
        assert duplicate.status_code == 200
        assert duplicate.json()["id"] == turn_id
        with SessionLocal() as db:
            assert [m.role for m in db.query(AiMessage).filter_by(conversation_id=cid).all()] == ["user"]
    finally:
        release.set()
        MockLLMHandler.blocked_tool_entered = None
        MockLLMHandler.blocked_tool_release = None
        for process in processes:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)
        for log in logs:
            log.close()


async def test_interrupted_turn_without_assistant_reply_is_visible_in_conversation():
    from app.models.ai_conversation import AiMessage
    from app.models.conversation_turn import ConversationTurn
    from app.routers.ai_conversations import get_conversation
    from app.services.conversation_turns import create_turn

    _, cid = await _create_story_and_conv()
    content = "只读核查车票来历"
    turn, _ = create_turn(
        conversation_id=cid, user_id=1, request_id=str(uuid.uuid4()),
        content=content, quote=None, chapter_context=None,
    )
    with SessionLocal() as db:
        db.add(AiMessage(conversation_id=cid, role="user", content=content))
        row = db.get(ConversationTurn, turn.id)
        row.status = "interrupted"
        row.error = "服务重启或任务心跳中断"
        db.commit()
        detail = get_conversation(cid, db=db, user=db.get(User, 1))

    assert [message.role for message in detail.messages] == ["user", "assistant"]
    assert "已中断" in detail.messages[-1].content
    assert "先查看章节" in detail.messages[-1].content
    with SessionLocal() as db:
        assert db.query(AiMessage).filter_by(conversation_id=cid).count() == 1


async def test_existing_interruption_reply_is_not_duplicated_on_read():
    from app.models.ai_conversation import AiMessage
    from app.models.conversation_turn import ConversationTurn
    from app.routers.ai_conversations import get_conversation
    from app.services.conversation_turns import create_turn

    _, cid = await _create_story_and_conv()
    turn, _ = create_turn(
        conversation_id=cid, user_id=1, request_id=str(uuid.uuid4()),
        content="只读核查", quote=None, chapter_context=None,
    )
    with SessionLocal() as db:
        db.add_all([
            AiMessage(conversation_id=cid, role="user", content="只读核查"),
            AiMessage(conversation_id=cid, role="assistant", content="（本轮对话已中断，请先查看章节。）"),
        ])
        db.get(ConversationTurn, turn.id).status = "interrupted"
        db.commit()
        detail = get_conversation(cid, db=db, user=db.get(User, 1))
    assert [message.role for message in detail.messages] == ["user", "assistant"]


async def test_interrupted_before_user_message_still_identifies_request():
    from app.models.conversation_turn import ConversationTurn
    from app.routers.ai_conversations import get_conversation
    from app.services.conversation_turns import create_turn

    _, cid = await _create_story_and_conv()
    turn, _ = create_turn(
        conversation_id=cid, user_id=1, request_id=str(uuid.uuid4()),
        content="检查旧票", quote=None, chapter_context=None,
    )
    with SessionLocal() as db:
        db.get(ConversationTurn, turn.id).status = "interrupted"
        db.commit()
        detail = get_conversation(cid, db=db, user=db.get(User, 1))
    assert len(detail.messages) == 1
    assert "上次请求：检查旧票" in detail.messages[0].content
    assert "已中断" in detail.messages[0].content


async def test_disconnect_during_tool_call_leaves_visible_interruption(monkeypatch):
    """关页时工具尚无文本 delta，也不能在会话里只留下用户指令。"""
    from types import SimpleNamespace

    from app.models.ai_conversation import AiMessage
    from app.routers.ai_conversations import ChatSendIn, send_message

    from app.services import agent_base

    state = {"closed": False}

    async def disconnected():
        return state["closed"]

    async def interrupted_agent(*_args, **_kwargs):
        yield {"type": "tool_start", "name": "write_chapter", "args": "chapter_number=2"}
        state["closed"] = True

    monkeypatch.setattr(agent_base, "stream_agent", interrupted_agent)
    _, cid = await _create_story_and_conv()
    db = SessionLocal()
    try:
        response = await send_message(
            cid, ChatSendIn(content="写第2章"),
            request=SimpleNamespace(is_disconnected=disconnected),
            db=db, user=db.get(User, 1),
        )
    finally:
        db.close()
    async for _ in response.body_iterator:
        pass

    with SessionLocal() as check_db:
        messages = check_db.query(AiMessage).filter_by(conversation_id=cid).order_by(AiMessage.id).all()
        assert [message.role for message in messages] == ["user", "assistant"]
        assert "已中断" in messages[1].content
        assert "先查看章节" in messages[1].content


async def test_close_immediately_after_thinking_leaves_visible_interruption():
    """首个 thinking 事件后立刻关页，同样不能留下孤立用户消息。"""
    from app.models.ai_conversation import AiMessage
    from app.routers.ai_conversations import ChatSendIn, send_message

    _, cid = await _create_story_and_conv()
    with SessionLocal() as db:
        response = await send_message(
            cid, ChatSendIn(content="写第2章"), db=db, user=db.get(User, 1)
        )
    first_event = await anext(response.body_iterator)
    assert first_event["event"] == "thinking"
    await response.body_iterator.aclose()

    with SessionLocal() as check_db:
        messages = check_db.query(AiMessage).filter_by(conversation_id=cid).order_by(AiMessage.id).all()
        assert [message.role for message in messages] == ["user", "assistant"]
        assert "已中断" in messages[1].content


async def test_send_message_reuses_conversation_history():
    """第二轮消息：历史被拼进 prompt（通过 mock 收到的请求体验证）。"""
    story_id, cid = await _create_story_and_conv()

    await _send(cid, "第一问")
    # 重置工具标记：第二轮也想看到工具调用（可选），但保留历史断言即可
    await _send(cid, "第二问")

    assert len(CAPTURED_REQUESTS) >= 3, "应有 ≥3 次 LLM 请求"
    last = CAPTURED_REQUESTS[-1]
    prompt_text = json.dumps(last, ensure_ascii=False)
    assert "第一问" in prompt_text, "历史应被拼进 prompt"


class ThinkingLLMHandler(BaseHTTPRequestHandler):
    """推理模型 mock：返回 reasoning_content（思考）+ content（正式回复）。"""

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        self.rfile.read(length or b"{}")
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        # 思考过程（OpenAI 推理模型用 reasoning_content 字段）
        for token in ["我", "要", "思", "考"]:
            chunk = {"choices": [{"delta": {"reasoning_content": token}}]}
            self.wfile.write(f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n".encode())
        # 正式回复
        for token in ["正", "式", "回", "复"]:
            chunk = {"choices": [{"delta": {"content": token}}]}
            self.wfile.write(f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n".encode())
        self.wfile.write(b"data: [DONE]\n\n")

    def log_message(self, *args):
        pass


async def test_thinking_content_not_leaked_to_reply():
    """推理模型的思考过程（reasoning_content）不得泄漏进正式回复。"""
    # 独立 mock server：返回思考 + 回复
    server = HTTPServer(("127.0.0.1", 0), ThinkingLLMHandler)
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        # 把端点指向 thinking mock
        db = SessionLocal()
        try:
            ep = db.query(LLMEndpoint).first()
            ep.base_url = f"http://127.0.0.1:{port}"
            db.commit()
        finally:
            db.close()

        story_id, cid = await _create_story_and_conv()
        body = await _send(cid, "你是谁")

        # 思考过程只在服务端消费，不能通过 SSE 暴露给前端。
        assert "reasoning" not in body
        assert "我要思考" not in body
        # 落库的 assistant 消息必须只含正式回复，不得含思考内容
        from app.models.ai_conversation import AiMessage

        db = SessionLocal()
        try:
            msgs = (
                db.query(AiMessage)
                .filter(AiMessage.conversation_id == cid)
                .order_by(AiMessage.id)
                .all()
            )
            assistant = [m for m in msgs if m.role == "assistant"][0]
            assert "要" not in assistant.content, "思考内容泄漏进回复"
            assert any(ch in assistant.content for ch in "正式回复"), assistant.content
        finally:
            db.close()
    finally:
        server.shutdown()
