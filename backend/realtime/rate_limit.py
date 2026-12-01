"""进程内滑动窗口限流（按 IP / 会话）。"""

from __future__ import annotations

import threading
import time
from collections import defaultdict, deque
from typing import Deque, Dict


class SlidingWindowRateLimiter:
    def __init__(self, limit: int, window_seconds: int = 60):
        self.limit = max(1, int(limit))
        self.window = max(1, int(window_seconds))
        self._events: Dict[str, Deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        if not key:
            return True
        now = time.monotonic()
        with self._lock:
            bucket = self._events[key]
            while bucket and now - bucket[0] > self.window:
                bucket.popleft()
            if len(bucket) >= self.limit:
                return False
            bucket.append(now)
            return True

    def retry_after(self, key: str) -> int:
        now = time.monotonic()
        with self._lock:
            bucket = self._events.get(key)
            if not bucket:
                return 0
            return max(0, int(self.window - (now - bucket[0])) + 1)

    def cleanup(self) -> None:
        now = time.monotonic()
        with self._lock:
            stale = [
                key
                for key, bucket in self._events.items()
                if not bucket or now - bucket[-1] > self.window * 2
            ]
            for key in stale:
                self._events.pop(key, None)
