"""Redis-backed fixed-window rate limiter (shared across API processes)."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass

from redis import Redis


@dataclass(frozen=True, slots=True)
class RateLimitResult:
    """Outcome of one rate-limit check."""

    allowed: bool
    limit: int
    remaining: int
    retry_after_seconds: int


class RateLimiter:
    """``limit`` hits per ``window_seconds`` per (scope, identity).

    Keys look like ``ratelimit:<scope>:<identity>:<window_index>`` and expire
    with the window, so they are easy to inspect in RedisInsight.
    """

    def __init__(
        self,
        client: Redis,
        window_seconds: int,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._client = client
        self._window = window_seconds
        self._clock = clock

    def hit(self, scope: str, identity: str, limit: int) -> RateLimitResult:
        """Count one request and report whether it is within the limit."""
        now = self._clock()
        window_index = int(now // self._window)
        key = f"ratelimit:{scope}:{identity}:{window_index}"
        pipe = self._client.pipeline()
        pipe.incr(key)
        pipe.expire(key, self._window, nx=True)
        count = int(pipe.execute()[0])
        retry_after = max(1, int(self._window - (now % self._window)))
        return RateLimitResult(
            allowed=count <= limit,
            limit=limit,
            remaining=max(0, limit - count),
            retry_after_seconds=retry_after,
        )
