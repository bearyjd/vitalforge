"""Per-minute and per-day call limits, in memory: one process, one user."""

import time
from collections import deque
from collections.abc import Callable


class RateLimited(Exception):
    def __init__(self, period: str) -> None:
        super().__init__(period)
        self.period = period


class CallLimiter:
    def __init__(self, per_minute: int, per_day: int, clock: Callable[[], float] = time.monotonic) -> None:
        self._limits = ((60.0, per_minute, "minute"), (86400.0, per_day, "day"))
        self._clock = clock
        self._calls: deque[float] = deque()

    def admit(self) -> None:
        now = self._clock()
        while self._calls and self._calls[0] <= now - 86400.0:
            self._calls.popleft()
        for window, limit, period in self._limits:
            if sum(1 for at in self._calls if at > now - window) >= limit:
                raise RateLimited(period)
        self._calls.append(now)
