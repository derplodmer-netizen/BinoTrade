"""Futures quotes from Bybit (category=linear, USDT perpetuals).

Binodex does not distribute futures quotes and says to take them from Bybit linear: the same feed its futures
engine prices on (Broker API docs, GET /pairs/futures). Public market data, no key.

Symbol mapping: Binodex `BTC` -> Bybit `BTCUSDT`; a multiplier prefix moves to the end (`1000PEPE` ->
`PEPE1000USDT`). Resolved once per symbol and cached.
"""
from __future__ import annotations

import logging
import re

import httpx

from .base import Candle

log = logging.getLogger("bybit")
BASE = "https://api.bybit.com"
INTERVALS = {"1m": "1", "5m": "5", "15m": "15", "1h": "60"}
_MULT = re.compile(r"^(1000000|100000|10000|1000)(.+)$")


def candidates(symbol: str) -> list[str]:
    s = symbol.strip().upper()
    out = [f"{s}USDT"]
    m = _MULT.match(s)
    if m:
        out.append(f"{m.group(2)}{m.group(1)}USDT")
    return out


class BybitFeed:
    def __init__(self, base_url: str = BASE, timeout: float = 8.0) -> None:
        self._http = httpx.AsyncClient(base_url=base_url, timeout=timeout)
        self._symbols: dict[str, str | None] = {}

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _kline(self, symbol: str, interval: str, limit: int) -> list | None:
        r = await self._http.get("/v5/market/kline", params={"category": "linear", "symbol": symbol,
                                                              "interval": interval, "limit": str(limit)})
        r.raise_for_status()
        body = r.json()
        if body.get("retCode") != 0:
            return None
        return (body.get("result") or {}).get("list") or None

    async def candles(self, symbol: str, tf: str, limit: int = 200) -> list[Candle]:
        """Candles oldest first, the bucket in progress included (callers drop it)."""
        interval = INTERVALS[tf]
        known = self._symbols.get(symbol)
        for cand in ([known] if known else candidates(symbol)):
            rows = await self._kline(cand, interval, limit)
            if rows:
                self._symbols[symbol] = cand
                out = [Candle(t=int(r[0]), o=float(r[1]), h=float(r[2]), l=float(r[3]), c=float(r[4])) for r in rows]
                return sorted(out, key=lambda k: k.t)
        log.info("bybit: no linear market for %s", symbol)
        return []
