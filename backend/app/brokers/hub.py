"""In-memory store of live ticks shared by providers, signals and the trade engine."""
from __future__ import annotations

import asyncio
import time
from collections import deque
from dataclasses import dataclass


@dataclass(frozen=True)
class Tick:
    ts: float      # unix seconds (provider epoch when available)
    price: float


class MarketHub:
    def __init__(self, history: int = 900) -> None:
        self._ticks: dict[str, deque[Tick]] = {}
        self._history = history
        self._cond = asyncio.Condition()
        self.provider_name = "none"
        self.connected = False

    # ---- writing -------------------------------------------------------
    async def push(self, symbol: str, price: float, ts: float | None = None) -> None:
        tick = Tick(ts if ts is not None else time.time(), float(price))
        buf = self._ticks.setdefault(symbol, deque(maxlen=self._history))
        if buf and tick.ts < buf[-1].ts:
            return  # out-of-order tick
        buf.append(tick)
        async with self._cond:
            self._cond.notify_all()

    def seed(self, symbol: str, ticks: list[tuple[float, float]]) -> None:
        buf = self._ticks.setdefault(symbol, deque(maxlen=self._history))
        for ts, price in sorted(ticks):
            if not buf or ts > buf[-1].ts:
                buf.append(Tick(ts, float(price)))

    # ---- reading -------------------------------------------------------
    def last(self, symbol: str) -> Tick | None:
        buf = self._ticks.get(symbol)
        return buf[-1] if buf else None

    def prices(self, symbol: str, n: int = 300) -> list[float]:
        buf = self._ticks.get(symbol)
        if not buf:
            return []
        return [t.price for t in list(buf)[-n:]]

    def is_fresh(self, symbol: str, stale_sec: float) -> bool:
        t = self.last(symbol)
        return t is not None and (time.time() - t.ts) <= stale_sec

    async def wait_tick_after(self, symbol: str, after_ts: float, timeout: float) -> Tick | None:
        """Return the first tick with ts >= after_ts, waiting up to `timeout` seconds."""
        deadline = time.monotonic() + timeout
        while True:
            buf = self._ticks.get(symbol)
            if buf:
                for t in buf:
                    if t.ts >= after_ts:
                        return t
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            async with self._cond:
                try:
                    await asyncio.wait_for(self._cond.wait(), timeout=min(remaining, 1.0))
                except asyncio.TimeoutError:
                    pass

    def price_at(self, symbol: str, ts: float) -> Tick | None:
        """Last tick at or before ts."""
        buf = self._ticks.get(symbol)
        if not buf:
            return None
        found = None
        for t in buf:
            if t.ts <= ts:
                found = t
            else:
                break
        return found
