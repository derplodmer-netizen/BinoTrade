"""BinodexAdapter: the ported BinoDexBroker behind the BinoTrade BrokerAdapter contract.

Nothing about Binodex is re-implemented here: orders go through BinoDexBroker (journal, reconciliation,
account kill switch, RealGuard), candles through BinoDexClient.get_chart, the catalog through OtcCatalog.
The adapter only converts types (cents <-> Decimal, buy/sell <-> up/down) and adds a short candle cache.
"""
from __future__ import annotations

import logging
import time
from decimal import Decimal

from ..base import (
    AssetInfo,
    BrokerError,
    BrokerFatal,
    BrokerUncertain,
    Candle,
    Opened,
    OpenedTrade,
    OrderRequest,
    Settled,
)
from .broker import BinoDexBroker
from .client import BinoDexClient
from .errors import BinoDexError, BinoDexRelinkRequired
from .market import BinoDexFeed, OtcCatalog, hub_key

log = logging.getLogger("binodex.adapter")

INTERVAL_MS = {"5s": 5_000, "1m": 60_000}
CACHE_SEC = {"5s": 2.0, "1m": 10.0}


def to_cents(d: Decimal) -> int:
    return int((d * 100).to_integral_value())


class CandleSource:
    """Closed candles from GET /broker/chart with a small cache (shared by API and worker code paths)."""

    def __init__(self, client: BinoDexClient, clock=time.time) -> None:
        self.client = client
        self.clock = clock
        self._cache: dict[tuple[int, str, int], tuple[float, list[Candle]]] = {}

    async def candles(self, asset_id: int, interval: str, limit: int) -> list[Candle]:
        step = INTERVAL_MS.get(interval)
        if step is None:
            raise BrokerError(f"unsupported interval {interval}")
        key = (asset_id, interval, limit)
        hit = self._cache.get(key)
        if hit and self.clock() - hit[0] < CACHE_SEC[interval]:
            return hit[1]
        now_ms = int(self.clock() * 1000)
        # same window rule as broker-web liveChartWindow(): start = now - k*interval, limit = k + 1
        k = limit + 1
        try:
            raw = await self.client.get_chart(asset_id, interval, now_ms - step * k, k + 1)
        except BinoDexError as exc:
            raise BrokerError(f"Binodex chart: {exc.message}") from exc
        closed = [Candle(t=c.t, o=c.o, h=c.h, l=c.l, c=c.c) for c in raw[:-1]][-limit:]   # last = forming
        self._cache[key] = (self.clock(), closed)
        if len(self._cache) > 500:
            self._cache.pop(next(iter(self._cache)))
        return closed


class BinodexAdapter:
    supports_execution = True

    def __init__(self, broker: BinoDexBroker, catalog: OtcCatalog, feed: BinoDexFeed | None,
                 candles: CandleSource) -> None:
        self.broker = broker
        self.catalog = catalog
        self.feed = feed
        self.source = candles
        self.name = broker.mode                       # bdx_demo | bdx_real
        self.account = "demo" if broker.is_demo else "real"

    # ------------------------------------------------------------------ info
    async def check_user(self, user_id: int):
        return await self.broker.check_user(user_id)

    async def assets(self, user_id: int | None, expiry_sec: int, min_payout: int) -> list[AssetInfo]:
        if not self.catalog.all():
            try:
                await self.catalog.refresh()
            except BinoDexError as exc:
                raise BrokerError(f"Binodex catalog: {exc.message}") from exc
        blocked: set[str] = set()
        if user_id is not None:
            r = await self.broker.accounts.restrictions(user_id)
            if r is not None:
                blocked = set(r.assets_disabled)
        out = []
        for p in self.catalog.all():
            why = self.catalog.check(p.id, expiry_sec, min_payout)
            reason = why.reason if why else None
            if reason is None and (p.symbol in blocked or str(p.id) in blocked):
                reason = "account_disabled"
            out.append(AssetInfo(asset_id=p.id, symbol=p.symbol, type=p.type, is_otc=p.is_otc, payout=p.payout,
                                 min_expiry=max(p.min_timeframe, 15), max_expiry=p.max_timeframe,
                                 open=p.market_open, tradable=reason is None, reason=reason))
        return out

    async def candles(self, asset_id: int, interval: str, limit: int) -> list[Candle]:
        return await self.source.candles(asset_id, interval, limit)

    async def balance(self, user_id: int) -> Decimal:
        cents = await self.broker.balance_cents(user_id)      # BrokerFatal / BrokerError mapped by the broker
        return Decimal(cents) / 100

    async def unresolved(self, user_id: int) -> bool:
        try:
            return bool(await self.broker.unresolved_orders(user_id))
        except Exception as exc:          # database problem: treat as unresolved (never trade blind)
            raise BrokerError(f"journal unavailable: {exc}") from exc

    # ------------------------------------------------------------------ trading
    async def open(self, req: OrderRequest) -> Opened:
        if req.direction not in ("up", "down"):
            raise BrokerFatal("bad_direction", "Неизвестное направление сделки")
        if self.feed is not None:
            await self.feed.watch(req.asset_id)
        o = await self.broker.open_trade(req.user_id, req.symbol, hub_key(req.asset_id),
                                         "buy" if req.direction == "up" else "sell", to_cents(req.stake),
                                         req.expiry_sec, session_id=req.session_id, trade_no=req.trade_no, step=1,
                                         client_ref=req.client_order_id)
        return Opened(ref=o.ref, open_price=o.open_price, open_ts=o.open_ts, expiry_ts=o.expiry_ts,
                      payout=o.payout, user_id=req.user_id, extra={"order_id": o.order_id})

    @staticmethod
    def _settled(s) -> Settled:
        return Settled(result=s.result, close_price=s.close_price, pnl=Decimal(s.profit_cents) / 100, payout=s.payout)

    async def settle(self, opened: Opened) -> Settled:
        ot = OpenedTrade(ref=opened.ref, open_price=opened.open_price, open_ts=opened.open_ts,
                         expiry_ts=opened.expiry_ts)
        ot.user_id = opened.user_id          # BinoDexBroker reads the user's history with it (Kairo contract)
        return self._settled(await self.broker.settle("", ot, ""))

    async def try_settle(self, user_id: int, ref: str) -> Settled | None:
        try:
            s = await self.broker.try_settle(user_id, int(ref))
        except BinoDexRelinkRequired as exc:
            raise BrokerUncertain(exc.message) from exc
        except BinoDexError as exc:
            raise BrokerError(exc.message) from exc
        return self._settled(s) if s is not None else None

    async def recover(self, user_id: int, client_order_id: str) -> Opened | None:
        order = await self.broker.order_by_ref(client_order_id)     # raises BrokerUncertain if undecidable
        if order is None or order.status != "confirmed" or order.broker_trade_id is None:
            return None
        return Opened(ref=str(order.broker_trade_id), open_price=order.open_price or 0.0,
                      open_ts=order.open_ts or order.sent_at.timestamp(),
                      expiry_ts=order.expiry_ts or (order.sent_at.timestamp() + order.duration),
                      payout=order.payout or 0, user_id=order.user_id, extra={"order_id": order.id})
