import asyncio

import pytest

from app.services import conversation_turns


def test_live_turn_replays_buffer_then_streams_new_events():
    async def scenario():
        turn_id = 987654
        condition = conversation_turns._ensure_live_turn(turn_id)
        try:
            await conversation_turns._publish_live_event(turn_id, "delta", "第一段")
            stream = conversation_turns.subscribe_live_turn(turn_id, after_seq=0)

            first = await anext(stream)
            assert first == {"seq": 1, "event": "delta", "data": "第一段"}

            await conversation_turns._publish_live_event(turn_id, "delta", "第二段")
            second = await anext(stream)
            assert second == {"seq": 2, "event": "delta", "data": "第二段"}

            conversation_turns._live_terminal.add(turn_id)
            async with condition:
                condition.notify_all()
            with pytest.raises(StopAsyncIteration):
                await anext(stream)
            await stream.aclose()
        finally:
            conversation_turns._live_events.pop(turn_id, None)
            conversation_turns._live_conditions.pop(turn_id, None)
            conversation_turns._live_terminal.discard(turn_id)

    asyncio.run(scenario())
