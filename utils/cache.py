import time
from typing import Any, Optional

class TTLCache:
    def __init__(self, ttl_seconds: float = 60, max_items: int = 512):
        self.ttl_seconds = ttl_seconds
        self.max_items = max_items
        self._store: dict[str, tuple[Any, float]] = {}

    def get(self, key: str) -> Optional[Any]:
        if key not in self._store:
            return None
        val, expires = self._store[key]
        if time.time() >= expires:
            del self._store[key]
            return None
        return val

    def set(self, key: str, value: Any, ttl_seconds: Optional[float] = None) -> None:
        if len(self._store) >= self.max_items:
            self._store.clear()
        ttl = ttl_seconds if ttl_seconds is not None else self.ttl_seconds
        self._store[key] = (value, time.time() + ttl)
