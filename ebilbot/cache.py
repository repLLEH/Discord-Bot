"""In-memory TTL cache shared by market-data calls."""

from __future__ import annotations

from typing import Any


class TtlCache:
    def __init__(self) -> None:
        self._items: dict[str, tuple[float, Any]] = {}

    def get(self, key: str, now: float) -> Any | None:
        item = self._items.get(key)
        if item is None:
            return None
        expires_at, value = item
        if now >= expires_at:
            del self._items[key]
            return None
        return value

    def set(self, key: str, value: Any, now: float, ttl: float) -> None:
        self._items[key] = (now + ttl, value)

    def clear(self) -> int:
        count = len(self._items)
        self._items.clear()
        return count

    def __len__(self) -> int:
        return len(self._items)
