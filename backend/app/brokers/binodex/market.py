"""BinoDex market data: pair catalog and quotes (ported from KAIRO VISION PRODUCTION).

BinoTrade changes: the catalog keeps OTC AND market ("Official") pairs, persisted to `assets`
(broker='binodex'). Trading on market pairs stays off unless allow_market=True (not verified through the
Broker API); signals and charts use both. `watch()` warms up quotes for one pair chosen by the user.

* OtcCatalog  — reads GET /broker/pairs/binary, keyed by asset id (the only unique key).
* BinoDexFeed — polls GET /broker/chart (5s candles) for a small watchlist of eligible pairs and
                pushes CLOSED candle closes into its own MarketHub under key `bdx:<asset_id>`.

Why candles and not ticks: broker-web gets live ticks only in the browser (Socket.IO price.update)
and falls back to polling /broker/chart every second (trade-room.tsx). A server-side Socket.IO
client is not confirmed to be accepted by broker-ws, so REST is used.

Why closed candles only: the signal indicators (EMA 8/21, RSI 14) need evenly spaced points.
A candle is treated as closed once a newer candle appears in the response, which does not depend
on the server clock. The forming candle is kept separately as the current price for display.

OTC prices are BinoDex's own synthetic quotes and differ from the real market (live check
2026-11-03: EUR/USD market 1.1188 vs OTC 1.1405), so Deriv/Binance are never used here.
"""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass

from sqlalchemy import select

from ...core.db import session_scope
from ...models import Asset
from ..hub import MarketHub
from .client import BinoDexClient
from .errors import BinoDexApiError, BinoDexError
from .types import BinaryPair

log = logging.getLogger("binodex.market")

CANDLE_INTERVAL = "5s"
CANDLE_MS = 5_000
WARMUP_CANDLES = 300            # analyze() looks at the last 240 points
PROVIDER_NAME = "binodex-otc"


def hub_key(asset_id: int) -> str:
    return f"bdx:{asset_id}"


@dataclass(frozen=True)
class Ineligible:
    asset_id: int
    reason: str     # not_otc | unknown | unlisted | closed | expiry | payout | stale_catalog | disabled


class OtcCatalog:
    def __init__(self, client: BinoDexClient, expiry_sec: int, min_payout: int, refresh_sec: float = 60.0,
                 allow_market: bool = False) -> None:
        self.client = client
        self.allow_market = allow_market       # trading on non-OTC pairs
        self.disabled: set[str] = set()        # admin-disabled asset ids
        self.expiry_sec = expiry_sec
        self.min_payout = min_payout
        self.refresh_sec = refresh_sec
        self._pairs: dict[int, BinaryPair] = {}
        self._loaded_at: float = 0.0          # monotonic time of the last successful refresh
        self.last_error: str | None = None

    # ------------------------------------------------------------------ state
    @property
    def fresh(self) -> bool:
        """Payouts and schedules older than 3 refresh periods are not trusted for trading."""
        return self._loaded_at > 0 and time.monotonic() - self._loaded_at <= 3 * self.refresh_sec

    def get(self, asset_id: int) -> BinaryPair | None:
        return self._pairs.get(asset_id)

    def all(self) -> list[BinaryPair]:
        return sorted(self._pairs.values(), key=lambda p: (-p.payout, p.id))

    def check(self, asset_id: int, expiry_sec: int | None = None, min_payout: int | None = None) -> Ineligible | None:
        """None when the pair can be traded with this expiry right now (quotes checked separately)."""
        if not self.fresh:
            return Ineligible(asset_id, "stale_catalog")
        pair = self._pairs.get(asset_id)
        if pair is None:
            return Ineligible(asset_id, "unknown")
        if not pair.is_otc and not self.allow_market:
            return Ineligible(asset_id, "not_otc")
        if str(asset_id) in self.disabled:
            return Ineligible(asset_id, "disabled")
        if not pair.market_open:
            return Ineligible(asset_id, "closed")
        if not pair.allows_expiry(expiry_sec or self.expiry_sec):
            return Ineligible(asset_id, "expiry")
        if pair.payout < (self.min_payout if min_payout is None else min_payout):
            return Ineligible(asset_id, "payout")
        return None

    def eligible(self, expiry_sec: int | None = None, min_payout: int | None = None) -> list[BinaryPair]:
        return [p for p in self.all() if self.check(p.id, expiry_sec, min_payout) is None]

    def listing(self, min_payout: int | None = None) -> list[dict]:
        """Every known pair for the UI, with the reason it cannot be traded right now (if any)."""
        out = []
        for p in self.all():
            why = self.check(p.id, None, min_payout)
            out.append({"asset_id": p.id, "symbol": p.symbol, "type": p.type, "is_otc": p.is_otc,
                        "payout": p.payout, "min_expiry": max(p.min_timeframe, 15), "max_expiry": p.max_timeframe,
                        "open": p.market_open, "tradable": why is None, "reason": why.reason if why else None})
        return out

    # ------------------------------------------------------------------ loading
    async def load_saved(self) -> None:
        """Last known list from the database. Not marked fresh: it is only a starting point."""
        async with session_scope() as s:
            rows = (await s.execute(select(Asset).where(Asset.broker == "binodex",
                                                        Asset.listed.is_(True)))).scalars().all()
        self._pairs = {r.asset_id: BinaryPair(id=r.asset_id, symbol=r.symbol, type=r.type, digits=r.digits,
                                              payout=r.payout, max_payout=r.max_payout,
                                              min_timeframe=r.min_timeframe, max_timeframe=r.max_timeframe,
                                              scheduled_until=r.scheduled_until, is_otc=r.is_otc)
                       for r in rows}
        self.disabled |= {str(r.asset_id) for r in rows if not r.enabled}

    async def refresh(self) -> None:
        pairs = await self.client.get_pairs()
        otc = {p.id: p for p in pairs}          # name kept from Kairo; holds OTC and market pairs
        if pairs and not any(p.is_otc for p in pairs):
            log.warning("binodex: %d pairs listed, none is OTC", len(pairs))
        async with session_scope() as s:
            saved = {r.asset_id: r for r in (await s.execute(select(Asset).where(Asset.broker == "binodex"))).scalars()}
            for p in otc.values():
                row = saved.get(p.id) or Asset(broker="binodex", asset_id=p.id, market="options")
                row.symbol, row.type, row.is_otc, row.digits = p.symbol, p.type, p.is_otc, p.digits
                row.payout, row.max_payout = p.payout, p.max_payout
                row.min_timeframe, row.max_timeframe, row.scheduled_until = p.min_timeframe, p.max_timeframe, p.scheduled_until
                row.listed = True
                if p.id not in saved:
                    s.add(row)
            for aid, row in saved.items():
                if aid not in otc and row.listed:
                    row.listed = False       # kept: open trades may still reference this asset id
        self._pairs = otc
        self._loaded_at = time.monotonic()
        self.last_error = None
        log.info("binodex catalog: %d pairs (%d OTC), %d eligible for %ss", len(pairs),
                 sum(1 for p in pairs if p.is_otc), len(self.eligible()), self.expiry_sec)


class BinoDexFeed:
    def __init__(self, client: BinoDexClient, catalog: OtcCatalog, hub: MarketHub, watchlist_size: int = 6,
                 poll_sec: float = 2.5, concurrency: int = 3) -> None:
        self.client = client
        self.catalog = catalog
        self.hub = hub
        self.watchlist_size = watchlist_size
        self.poll_sec = poll_sec
        self._sem = asyncio.Semaphore(concurrency)
        self._last_closed: dict[int, int] = {}            # asset id -> open time (ms) of last pushed candle
        self.current: dict[int, tuple[float, float]] = {}  # asset id -> (forming candle close, local ts)
        self.watchlist: list[int] = []
        self._stop = asyncio.Event()
        self._backoff_until = 0.0
        self._seen: dict[int, float] = {}                   # asset id -> monotonic time of the last good answer
        self._now = time.monotonic                          # replaceable in tests
        hub.provider_name = PROVIDER_NAME

    def stop(self) -> None:
        self._stop.set()

    def is_fresh(self, asset_id: int, stale_sec: float) -> bool:
        """Quotes count as fresh when BinoDex answered for this pair recently, measured on THIS machine's
        monotonic clock. Comparing BinoDex candle times with the local wall clock wrongly marked every
        pair stale on computers whose clock is off by more than stale_sec (common on Windows)."""
        seen = self._seen.get(asset_id)
        return seen is not None and self._now() - seen <= max(stale_sec, 2 * self.poll_sec + 5) \
            and len(self.hub.prices(hub_key(asset_id), 1)) > 0

    def prices(self, asset_id: int, n: int = 300) -> list[float]:
        return self.hub.prices(hub_key(asset_id), n)

    def last_price(self, asset_id: int) -> float | None:
        cur = self.current.get(asset_id)
        if cur:
            return cur[0]
        t = self.hub.last(hub_key(asset_id))
        return t.price if t else None

    # ------------------------------------------------------------------ watchlist
    def choose_watchlist(self) -> list[int]:
        return [p.id for p in self.catalog.eligible()[: self.watchlist_size]]

    async def watch(self, asset_id: int) -> bool:
        """Make sure quotes of one pair (chosen by the user) are loaded and kept fresh."""
        if asset_id not in self.watchlist:
            self.watchlist = [*self.watchlist, asset_id][-max(self.watchlist_size * 2, 8):]
        if not self.is_fresh(asset_id, 15):
            fn = self.warmup if len(self.hub.prices(hub_key(asset_id), 50)) < 40 else self.poll
            await self._guarded(fn, asset_id)
        return self.is_fresh(asset_id, 15)

    async def sync_watchlist(self) -> None:
        wanted = self.choose_watchlist()
        new = [a for a in wanted if a not in self._last_closed]
        if new:
            await asyncio.gather(*(self._guarded(self.warmup, a) for a in new))
        pinned = [a for a in self.watchlist if a not in wanted][-self.watchlist_size:]
        self.watchlist = wanted + pinned

    # ------------------------------------------------------------------ candles
    async def warmup(self, asset_id: int) -> None:
        now = int(time.time() * 1000)
        # Same window rule as broker-web liveChartWindow(): start = now - k*interval, limit = k + 1.
        k = WARMUP_CANDLES + 1
        candles = await self.client.get_chart(asset_id, CANDLE_INTERVAL, now - CANDLE_MS * k, k + 1)
        await self._ingest(asset_id, candles, seed=True)

    async def poll(self, asset_id: int) -> None:
        now = int(time.time() * 1000)
        candles = await self.client.get_chart(asset_id, CANDLE_INTERVAL, now - CANDLE_MS * 4, 5)
        await self._ingest(asset_id, candles, seed=False)

    async def _ingest(self, asset_id: int, candles, seed: bool) -> None:
        if not candles:
            return
        forming, closed = candles[-1], candles[:-1]
        self.current[asset_id] = (forming.c, time.time())
        self._seen[asset_id] = self._now()
        last = self._last_closed.get(asset_id, 0)
        fresh = [c for c in closed if c.t > last]
        key = hub_key(asset_id)
        if seed:
            self.hub.seed(key, [((c.t + CANDLE_MS) / 1000, c.c) for c in fresh])
        else:
            for c in fresh:
                await self.hub.push(key, c.c, (c.t + CANDLE_MS) / 1000)
        self._last_closed[asset_id] = fresh[-1].t if fresh else last

    async def _guarded(self, fn, asset_id: int) -> bool:
        async with self._sem:
            try:
                await fn(asset_id)
                return True
            except BinoDexApiError as exc:
                if exc.is_rate_limited:
                    self._backoff_until = time.monotonic() + 30
                    log.warning("binodex chart rate-limited, pausing quotes for 30s")
                else:
                    log.info("binodex chart %s for %s: %s", exc.status, asset_id, exc.message)
            except BinoDexError as exc:
                log.info("binodex chart failed for %s: %s", asset_id, exc.message)
            return False

    async def ensure_ready(self, n: int | None = None) -> int:
        """On demand (a user is about to trade and nothing looks fresh): refresh the pair list if it is old,
        then load quotes for the best eligible pairs right now instead of waiting for the background loop.
        Returns how many pairs have fresh quotes afterwards."""
        if not self.catalog.fresh:
            try:
                await self.catalog.refresh()
            except BinoDexError as exc:
                log.warning("binodex catalog refresh on demand failed: %s", exc.message)
        ids = [p.id for p in self.catalog.eligible()[: n or self.watchlist_size]]
        todo = [a for a in ids if not self.is_fresh(a, 15)]
        await asyncio.gather(*(self._guarded(self.warmup if a not in self._last_closed or
                                             len(self.hub.prices(hub_key(a), 50)) < 40 else self.poll, a)
                               for a in todo))
        self.watchlist = list(dict.fromkeys([*ids, *self.watchlist]))[: max(self.watchlist_size, len(ids))]
        return sum(1 for a in ids if self.is_fresh(a, 15))

    async def tick(self) -> None:
        """One poll round over the watchlist."""
        if time.monotonic() < self._backoff_until:
            return
        results = await asyncio.gather(*(self._guarded(self.poll, a) for a in self.watchlist))
        self.hub.connected = bool(results) and any(results)

    # ------------------------------------------------------------------ loops
    async def run(self) -> None:
        await self.catalog.load_saved()
        next_catalog = 0.0
        while not self._stop.is_set():
            if time.monotonic() >= next_catalog:
                try:
                    await self.catalog.refresh()
                    next_catalog = time.monotonic() + self.catalog.refresh_sec
                except BinoDexError as exc:
                    self.catalog.last_error = exc.message
                    log.warning("binodex catalog refresh failed: %s", exc.message)
                    next_catalog = time.monotonic() + min(15.0, self.catalog.refresh_sec)
                await self.sync_watchlist()
            await self.tick()
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=self.poll_sec)
            except asyncio.TimeoutError:
                pass
        self.hub.connected = False
