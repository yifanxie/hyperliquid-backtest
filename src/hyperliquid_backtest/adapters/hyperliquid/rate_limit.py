from __future__ import annotations

import asyncio
from dataclasses import dataclass
from time import monotonic


@dataclass
class AsyncTokenBucket:
    capacity: float
    refill_per_second: float

    def __post_init__(self) -> None:
        self._tokens = self.capacity
        self._updated_at = monotonic()
        self._lock = asyncio.Lock()

    async def acquire(self, weight: float = 1) -> None:
        async with self._lock:
            while True:
                now = monotonic()
                elapsed = now - self._updated_at
                self._tokens = min(self.capacity, self._tokens + elapsed * self.refill_per_second)
                self._updated_at = now
                if self._tokens >= weight:
                    self._tokens -= weight
                    return
                wait_for = (weight - self._tokens) / self.refill_per_second
                await asyncio.sleep(min(wait_for, 1))
