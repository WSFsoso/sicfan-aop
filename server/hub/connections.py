import asyncio

from fastapi import WebSocket


class DeviceConnections:
    """In-memory delivery hints; durable task state always remains in SQLite."""

    def __init__(self) -> None:
        self._connections: dict[str, WebSocket] = {}
        self._lock = asyncio.Lock()

    async def register(self, device_id: str, websocket: WebSocket) -> None:
        async with self._lock:
            previous = self._connections.get(device_id)
            self._connections[device_id] = websocket
        if previous is not None:
            await previous.close(code=1012, reason="Replaced by a newer connection")

    async def unregister(self, device_id: str, websocket: WebSocket) -> None:
        async with self._lock:
            if self._connections.get(device_id) is websocket:
                self._connections.pop(device_id, None)

    async def send_task(self, device_id: str, message: dict) -> bool:
        async with self._lock:
            websocket = self._connections.get(device_id)
        if websocket is None:
            return False
        try:
            await websocket.send_json(message)
            return True
        except RuntimeError:
            await self.unregister(device_id, websocket)
            return False


device_connections = DeviceConnections()
