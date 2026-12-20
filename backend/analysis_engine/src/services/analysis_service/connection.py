"""WebSocket connection manager for analysis progress broadcasting."""

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from fastapi import WebSocket

class _ConnectionManager:
    """Manage WebSocket connections per novel_id for analysis progress broadcasting."""

    def __init__(self):
        self._connections: dict[str, list[WebSocket]] = {}

    async def connect(self, novel_id: str, ws: WebSocket) -> None:
        await ws.accept()
        self._connections.setdefault(novel_id, []).append(ws)

    def disconnect(self, novel_id: str, ws: WebSocket) -> None:
        conns = self._connections.get(novel_id, [])
        if ws in conns:
            conns.remove(ws)

    async def broadcast(self, novel_id: str, data: dict) -> None:
        conns = self._connections.get(novel_id, [])
        dead: list[WebSocket] = []
        # Inject novel_id so the frontend can filter stale/cross-novel messages
        payload = {**data, "novel_id": novel_id}
        for ws in conns:
            try:
                await ws.send_json(payload)
            except Exception:
                dead.append(ws)
        for ws in dead:
            conns.remove(ws)


# Module-level singleton
manager = _ConnectionManager()


