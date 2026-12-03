"""MockBrokerAdapter (MOCK_MODE): synthetic quotes and synthetic results for development and tests.

Never touches a real account, never calls a network. Every asset symbol ends with " (MOCK)", the adapter's
account is "mock" and every trade is stored with account='mock', so mock statistics can never be mixed
with DEMO or REAL ones. Prices are a deterministic function of time and asset (smooth trend waves + seeded
noise), so the same moment always gives the same price and settlement is reproducible.
"""
from __future__ import annotations

import asyncio
import hashlib
import math
import time
import uuid
from decimal import Decimal

from .base import (
    AssetInfo,
    BrokerError,
    BrokerUncertain,
    Candle,
    Opened,
    OrderRequest,
    Settled,
)

MOCK_ASSETS = [
    # asset_id, symbol, type, is_otc, payout, base price
    (900001, "EUR/USD (MOCK)", "currency", True, 92, 1.0850),
    (900002, "GBP/USD (MOCK)", "currency", True, 90, 1.2650),
    (900003, "USD/JPY (MOCK)", "currency", True, 88, 151.20),
    (900004, "BTC (MOCK)", "cryptocurrency", True, 86, 64000.0),
    (900005, "I:DJI (MOCK)", "index", True, 82, 39000.0),
    (900006, "AUD/CAD (MOCK)", "currency", True, 74, 0.9010),     # below the default payout floor
]
INTERVAL_MS = {"5s": 5_000, "1m": 60_000}


def _noise(asset_id: int, k: int) -> float:
    h = hashlib.blake2b(f"{asset_id}:{k}".encode(), digest_size=8).digest()
    return int.from_bytes(h, "big") / 2**64 - 0.5


class MockBrokerAdapter:
    name = "mock"
    account = "mock"
    supports_execution = True

    def __init__(self, clock=time.time, sleep=asyncio.sleep, start_balance: Decimal = Decimal("10000"),
                 settle_delay: float = 1.0) -> None:
        self.clock = clock
        self._sleep = sleep
        self.start_balance = start_balance
        self.balances: dict[int, Decimal] = {}
        self.trades: dict[str, dict] = {}
        self.by_client: dict[str, str] = {}
        self.settle_delay = settle_delay
        self.fail_next_open: list[str] = []         # tests: "error" | "fatal" | "uncertain"
        self.connected = True
        self._assets = {a[0]: a for a in MOCK_ASSETS}

    # ------------------------------------------------------------------ prices
    def price_at(self, asset_id: int, t_sec: float) -> float:
        a = self._assets.get(asset_id)
        if a is None:
            raise BrokerError("unknown mock asset")
        base = a[5]
        wave = 0.004 * math.sin(t_sec / 2700 + asset_id % 11) + 0.0015 * math.sin(t_sec / 420 + asset_id % 5)
        k = int(t_sec // 5)
        noise = 0.00012 * (_noise(asset_id, k) + 0.5 * _noise(asset_id, k // 3))
        return round(base * (1 + wave + noise), 6)

    async def candles(self, asset_id: int, interval: str, limit: int) -> list[Candle]:
        if not self.connected:
            raise BrokerError("mock broker offline")
        step = INTERVAL_MS.get(interval)
        if step is None:
            raise BrokerError(f"unsupported interval {interval}")
        now_ms = int(self.clock() * 1000)
        last_closed = now_ms // step * step - step
        out = []
        for i in range(limit - 1, -1, -1):
            t = last_closed - i * step
            pts = [self.price_at(asset_id, (t + j * step / 4) / 1000) for j in range(5)]
            out.append(Candle(t=t, o=pts[0], h=max(pts), l=min(pts), c=pts[-1]))
        return out

    # ------------------------------------------------------------------ catalog / account
    async def check_user(self, user_id: int):
        return None

    async def assets(self, user_id, expiry_sec: int, min_payout: int) -> list[AssetInfo]:
        if not self.connected:
            raise BrokerError("mock broker offline")
        return [AssetInfo(asset_id=a[0], symbol=a[1], type=a[2], is_otc=a[3], payout=a[4], min_expiry=15,
                          max_expiry=3600, open=True, tradable=a[4] >= min_payout,
                          reason=None if a[4] >= min_payout else "payout")
                for a in MOCK_ASSETS]

    async def balance(self, user_id: int) -> Decimal:
        if not self.connected:
            raise BrokerError("mock broker offline")
        return self.balances.setdefault(user_id, self.start_balance)

    async def unresolved(self, user_id: int) -> bool:
        return False

    # ------------------------------------------------------------------ trading
    async def open(self, req: OrderRequest) -> Opened:
        if self.fail_next_open:
            kind = self.fail_next_open.pop(0)
            if kind == "uncertain":
                ref = uuid.uuid4().hex[:12]                  # created, but the answer is "lost"
                self._store(req, ref)
                raise BrokerUncertain("mock: response lost")
            if kind == "fatal":
                from .base import BrokerFatal
                raise BrokerFatal("broker_rejected", "mock: rejected")
            raise BrokerError("mock: temporary failure")
        if req.client_order_id in self.by_client:           # idempotent by client order id
            t = self.trades[self.by_client[req.client_order_id]]
            return self._opened(t)
        bal = await self.balance(req.user_id)
        if req.stake > bal:
            from .base import BrokerFatal
            raise BrokerFatal("no_balance", "Недостаточно средств на mock-счёте")
        t = self._store(req, uuid.uuid4().hex[:12])
        return self._opened(t)

    def _store(self, req: OrderRequest, ref: str) -> dict:
        now = self.clock()
        a = self._assets[req.asset_id]
        t = {"ref": ref, "user_id": req.user_id, "asset_id": req.asset_id, "direction": req.direction,
             "stake": req.stake, "payout": a[4], "open_ts": now, "expiry_ts": now + req.expiry_sec,
             "open_price": self.price_at(req.asset_id, now), "client": req.client_order_id}
        self.balances[req.user_id] = self.balances.setdefault(req.user_id, self.start_balance) - req.stake
        self.trades[ref] = t
        self.by_client[req.client_order_id] = ref
        return t

    @staticmethod
    def _opened(t: dict) -> Opened:
        return Opened(ref=t["ref"], open_price=t["open_price"], open_ts=t["open_ts"], expiry_ts=t["expiry_ts"],
                      payout=t["payout"], user_id=t["user_id"])

    def _result(self, t: dict) -> Settled:
        close = self.price_at(t["asset_id"], t["expiry_ts"])
        diff = close - t["open_price"]
        if diff == 0:
            result, pnl = "refund", Decimal("0")
        elif (diff > 0) == (t["direction"] == "up"):
            result = "win"
            pnl = (t["stake"] * Decimal(t["payout"]) / 100).quantize(Decimal("0.01"))
        else:
            result, pnl = "loss", -t["stake"]
        if not t.get("settled"):
            t["settled"] = True
            back = t["stake"] + pnl if result != "loss" else Decimal("0")
            self.balances[t["user_id"]] += back
        return Settled(result=result, close_price=close, pnl=pnl, payout=t["payout"])

    async def settle(self, opened: Opened) -> Settled:
        wait = opened.expiry_ts + self.settle_delay - self.clock()
        if wait > 0:
            await self._sleep(wait)
        t = self.trades.get(opened.ref)
        if t is None:
            raise BrokerUncertain("mock: trade not found")
        return self._result(t)

    async def try_settle(self, user_id: int, ref: str) -> Settled | None:
        t = self.trades.get(ref)
        if t is None or self.clock() < t["expiry_ts"]:
            return None
        return self._result(t)

    async def recover(self, user_id: int, client_order_id: str) -> Opened | None:
        ref = self.by_client.get(client_order_id)
        return self._opened(self.trades[ref]) if ref else None
