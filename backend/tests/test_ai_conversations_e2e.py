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
from http.server import BaseHTTPRequestHandler, HTTPServer

os.environ["DATABASE_URL"] = "sqlite:////tmp/lazilynovel_chat_e2e.db"

import pytest  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.security import encrypt_secret  # noqa: E402
from shared.models.llm_endpoint import LLMEndpoint, LLMEndpointKind  # noqa: E402
from shared.models.user import User  # noqa: E402

pytestmark = pytest.mark.asyncio

# 记录 mock 收到的所有请求体（供历史断言）
CAPTURED_REQUESTS: list[dict] = []


class MockLLMHandler(BaseHTTPRequestHandler):
    """第一个带 tools 的请求返回工具调用；其余请求返回纯文本。"""

    first_tool_request_served = False

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(length) or b"{}")
        CAPTURED_REQUESTS.append(body)
        has_tools = bool(body.get("tools"))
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
async def _db(mock_llm_server, monkeypatch):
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

    MockLLMHandler.first_tool_request_served = False
    CAPTURED_REQUESTS.clear()
    Base.metadata.create_all(engine)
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
    Base.metadata.drop_all(engine)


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
