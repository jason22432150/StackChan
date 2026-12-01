"""偏好與重要事件記憶 API 輔助（Phase 3）。"""

from __future__ import annotations

from typing import Any

from app.storage import Storage


class MemoryService:
    def __init__(self, storage: Storage) -> None:
        self.storage = storage

    def list_memories(self, *, limit: int = 50) -> list[dict[str, Any]]:
        return self.storage.list_memories(limit=limit)

    def add(self, *, kind: str, summary: str, importance: int = 1) -> dict[str, Any]:
        mid = self.storage.add_memory(kind=kind, summary=summary, importance=importance)
        items = self.storage.list_memories(limit=1)
        for item in items:
            if int(item["id"]) == mid:
                return item
        return {"id": mid, "kind": kind, "summary": summary, "importance": importance}

    def delete(self, memory_id: int) -> bool:
        return self.storage.delete_memory(memory_id)

    def clear(self) -> int:
        return self.storage.clear_memories()

    def get_preference(self, key: str) -> Any | None:
        return self.storage.get_preference(key)

    def set_preference(self, key: str, value: Any) -> None:
        self.storage.set_preference(key, value)
