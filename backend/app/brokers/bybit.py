"""Futures quotes for the Binodex futures pairs.

Binodex does not distribute futures quotes and points to Bybit linear as the feed its futures engine prices on
(Broker API docs, GET /pairs/futures). Bybit refuses requests from some server regions (it answers 403 to US
data centres, where Railway runs by default), so the feed falls back to other public USDT-perpetual / spot
candles of the same coin, which track Bybit within a few hundredths of a percent:

    Bybit linear  ->  OKX USDT swap  ->  Binance spot (data-api.binance.vision)  ->  Gate USDT futures

Symbol mapping: Binodex `BTC` -> `BTCUSDT`. A multiplier prefix (`1000PEPE`) is a price per 1000 coins: Bybit
lists it as `1000PEPEUSDT`; the others quote one coin, so their prices are multiplied by 1000. The source that
worked for a symbol is remembered; a source that fails moves the symbol to the next one.
"""
from __future__ import annotations

import logging
import re
import time

import httpx

from .base import Candle

log = logging.getLogger("futures_feed")
_MULT = re.compile(r"^(1000000|100000|10000|1000)(.+)$")

BYBIT_TF = {"1m": "1", "5m": "5", "15m": "15", "1h": "60"}
OKX_TF = {"1m": "1m", "5m": "5m", "15m": "15m", "1h": "1H"}
BINANCE_TF = {"1m": "1m", "5m": "5m", "15m": "15m", "1h": "1h"}
GATE_TF = {"1m": "1m", "5m": "5m", "15m": "15m", "1h": "1h"}


def split(symbol: str) -> tuple[str, int]:
    """('1000PEPE') -> ('PEPE', 1000); ('BTC') -> ('BTC', 1)."""
    s = symbol.strip().upper()
    m = _MULT.match(s)
    return (m.group(2), int(m.group(1))) if m else (s, 1)


def candidates(symbol: str) -> list[str]:
    """Bybit linear symbols to try."""
    s = symbol.strip().upper()
    out = [f"{s}USDT"]
    coin, mult = split(s)
    if mult > 1:
        out.append(f"{coin}{mult}USDT")
    return out


def _scaled(rows: list[Candle], k: float) -> list[Candle]:
    if k == 1:
        return rows
    return [Candle(t=c.t, o=c.o * k, h=c.h * k, l=c.l * k, c=c.c * k) for c in rows]


class BybitFeed:
    """Futures candles with fallbacks (the name stays for the container field)."""

    SOURCES = ("bybit", "okx", "binance", "gate")

    def __init__(self, timeout: float = 8.0) -> None:
        self._http = httpx.AsyncClient(timeout=timeout, headers={"User-Agent": "BinoTrade/1.0"})
        self._source: dict[str, str] = {}           # symbol -> source that worked
        self._down: dict[str, float] = {}           # source -> monotonic time until which it is skipped

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _bybit(self, symbol: str, tf: str, limit: int) -> list[Candle]:
        for cand in candidates(symbol):
            r = await self._http.get("https://api.bybit.com/v5/market/kline",
                                     params={"category": "linear", "symbol": cand, "interval": BYBIT_TF[tf],
                                             "limit": str(min(limit, 1000))})
            r.raise_for_status()
            body = r.json()
            rows = ((body.get("result") or {}).get("list") or []) if body.get("retCode") == 0 else []
            if rows:
                return [Candle(t=int(x[0]), o=float(x[1]), h=float(x[2]), l=float(x[3]), c=float(x[4])) for x in rows]
        return []

    async def _okx(self, symbol: str, tf: str, limit: int) -> list[Candle]:
        coin, mult = split(symbol)
        r = await self._http.get("https://www.okx.com/api/v5/market/candles",
                                 params={"instId": f"{coin}-USDT-SWAP", "bar": OKX_TF[tf], "limit": str(min(limit, 300))})
        r.raise_for_status()
        rows = r.json().get("data") or []
        return _scaled([Candle(t=int(x[0]), o=float(x[1]), h=float(x[2]), l=float(x[3]), c=float(x[4])) for x in rows],
                       mult)

    async def _binance(self, symbol: str, tf: str, limit: int) -> list[Candle]:
        coin, mult = split(symbol)
        r = await self._http.get("https://data-api.binance.vision/api/v3/klines",
                                 params={"symbol": f"{coin}USDT", "interval": BINANCE_TF[tf], "limit": str(min(limit, 1000))})
        if r.status_code == 400:            # unknown symbol
            return []
        r.raise_for_status()
        return _scaled([Candle(t=int(x[0]), o=float(x[1]), h=float(x[2]), l=float(x[3]), c=float(x[4]))
                        for x in r.json()], mult)

    async def _gate(self, symbol: str, tf: str, limit: int) -> list[Candle]:
        coin, mult = split(symbol)
        r = await self._http.get("https://api.gateio.ws/api/v4/futures/usdt/candlesticks",
                                 params={"contract": f"{coin}_USDT", "interval": GATE_TF[tf], "limit": str(min(limit, 1000))})
        if r.status_code == 400:
            return []
        r.raise_for_status()
        return _scaled([Candle(t=int(x["t"]) * 1000, o=float(x["o"]), h=float(x["h"]), l=float(x["l"]), c=float(x["c"]))
                        for x in r.json()], mult)

    async def candles(self, symbol: str, tf: str, limit: int = 200) -> list[Candle]:
        """Candles oldest first, the bucket in progress included (callers drop it). [] when no source has it."""
        known = self._source.get(symbol)
        order = ([known] if known else []) + [s for s in self.SOURCES if s != known]
        now = time.monotonic()
        for src in order:
            if self._down.get(src, 0) > now and src != known:
                continue
            try:
                rows = await getattr(self, f"_{src}")(symbol, tf, limit)
            except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError) as exc:
                status = getattr(getattr(exc, "response", None), "status_code", None)
                log.warning("futures feed %s failed for %s: %s %s", src, symbol, type(exc).__name__, status or "")
                if status in (403, 451) or isinstance(exc, httpx.TransportError):
                    self._down[src] = now + 600          # region block or unreachable: skip it for 10 minutes
                continue
            if rows:
                if self._source.get(symbol) != src:
                    log.info("futures feed: %s quotes from %s", symbol, src)
                self._source[symbol] = src
                return sorted(rows, key=lambda k: k.t)
        log.info("futures feed: no source has %s", symbol)
        return []
