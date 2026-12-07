import asyncio
import json
from collections import defaultdict
from datetime import UTC, datetime
from typing import Any

from fastapi import WebSocket


class ConnectionManager:
    def __init__(self) -> None:
        self._project_connections: dict[str, set[WebSocket]] = defaultdict(set)
        self._lock = asyncio.Lock()
        # Event loop that owns the WebSocket connections. Sync route handlers run in a
        # worker thread pool with no running loop, so events are handed over thread-safely.
        self._loop: asyncio.AbstractEventLoop | None = None
        self._background: set[asyncio.Future] = set()

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    async def connect(self, project_id: str, websocket: WebSocket) -> None:
        await websocket.accept()
        self._loop = asyncio.get_running_loop()
        async with self._lock:
            self._project_connections[project_id].add(websocket)

    async def disconnect(self, project_id: str, websocket: WebSocket) -> None:
        async with self._lock:
            conns = self._project_connections.get(project_id)
            if conns and websocket in conns:
                conns.remove(websocket)

    async def broadcast_project(self, project_id: str, event_type: str, payload: dict[str, Any]) -> None:
        message = json.dumps(
            {
                "event": event_type,
                "project_id": project_id,
                "payload": payload,
                "timestamp": datetime.now(UTC).isoformat(),
            },
            default=str,
        )
        async with self._lock:
            targets = list(self._project_connections.get(project_id, set()))
        dead: list[WebSocket] = []
        for ws in targets:
            try:
                await ws.send_text(message)
            except Exception:  # noqa: BLE001 - any send failure means the socket is gone
                dead.append(ws)
        if dead:
            async with self._lock:
                for ws in dead:
                    self._project_connections[project_id].discard(ws)

    def connection_count(self, project_id: str) -> int:
        return len(self._project_connections.get(project_id, set()))

    def emit_sync(self, project_id: str, event_type: str, payload: dict[str, Any]) -> None:
        """Broadcast from sync or async code. Never raises: realtime delivery is best-effort,
        the database remains the source of truth and clients refetch on every event."""
        coro = self.broadcast_project(project_id, event_type, payload)
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is not None:
            task = running.create_task(coro)
            self._background.add(task)
            task.add_done_callback(self._background.discard)
            return
        loop = self._loop
        if loop is None or loop.is_closed() or not self._project_connections.get(project_id):
            coro.close()
            return
        fut = asyncio.run_coroutine_threadsafe(coro, loop)
        self._background.add(fut)
        fut.add_done_callback(self._background.discard)


ws_manager = ConnectionManager()
