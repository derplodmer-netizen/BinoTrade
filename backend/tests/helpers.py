"""Shared helpers for tests that run without a database or network."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from app.brokers.base import AssetInfo, Candle
from app.core.runtime_rules import merge
from app.trading.scanner import ScanResult
from app.trading.signal_engine import OptionSignal


def run(coro):
    return asyncio.run(coro)


class FakeClock:
    """Virtual time: sleep() advances it instantly."""

    def __init__(self, start: datetime | None = None) -> None:
        self.t = (start or datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)).timestamp()

    def now(self) -> datetime:
        return datetime.fromtimestamp(self.t, timezone.utc)

    def time(self) -> float:
        return self.t

    async def sleep(self, sec: float) -> None:
        self.t += max(0.0, float(sec))
        await asyncio.sleep(0)


@dataclass
class Env:
    """Minimal Settings-like object for runtime_rules.merge."""
    auto_trading_enabled: bool = True
    real_trading_enabled: bool = False
    binodex_real_trading: bool = False
    mock_mode: bool = True
    signal_mode_enabled: bool = True
    min_asset_payout: int = 80
    default_expiry: int = 60
    expiries: tuple = (60, 120, 180, 300)
    min_stake: Decimal = Decimal("1")
    max_stake: Decimal = Decimal("100")
    max_session_loss: Decimal = Decimal("100")
    max_daily_loss: Decimal = Decimal("200")
    max_balance_share: Decimal = Decimal("0.05")
    max_trades_per_session: int = 20
    max_session_duration: int = 3600
    min_trade_interval_sec: int = 10
    signal_decision_window: int = 10
    welcome_tokens: int = 60
    referral_tokens: int = 50
    signal_token_cost: int = 1
    auto_trade_token_cost: int = 5
    deposit_bonus_tokens: int = 0
    deposit_tokens_per_usd: int = 1


def rules_from(env: Env | None = None, overrides: dict | None = None):
    eff = merge(env or Env(), overrides or {})

    async def provider():
        return eff
    return provider


def make_signal(direction: str = "up", symbol: str = "EUR/USD (MOCK)", expiry: int = 60) -> OptionSignal:
    return OptionSignal(symbol=symbol, direction=direction, price=1.085, quote_ts_ms=0, expiry_sec=expiry,
                        timeframe="1m/5s", risk="MEDIUM", strength=75, basis="test", summary="test")


class FixedScanner:
    """Returns the same signal for the first tradable candidate (engine tests do not test the strategy)."""

    def __init__(self, direction: str = "up") -> None:
        self.direction = direction
        self.calls = 0

    async def best(self, adapter, candidates, expiry_sec, now_ms):
        self.calls += 1
        if not candidates:
            return None, {}, 0
        a: AssetInfo = candidates[0]
        return ScanResult(a, make_signal(self.direction, a.symbol, expiry_sec)), {}, 0


def trend_candles(n: int, step_ms: int, start_price: float, drift: float, end_ms: int, wiggle: float = 0.0) -> list[Candle]:
    """Synthetic candles ending at end_ms with a steady drift per candle and an alternating wiggle."""
    out = []
    p = start_price
    for i in range(n):
        t = end_ms - (n - i) * step_ms
        o = p
        c = p + drift + (wiggle if i % 2 else -wiggle)
        out.append(Candle(t=t, o=o, h=max(o, c) + abs(drift) * 0.3, l=min(o, c) - abs(drift) * 0.3, c=c))
        p = c
    return out


def session_kwargs(**over) -> dict:
    base = dict(user_id=7, account="mock", broker_mode="mock", status="running", stake=Decimal("10"),
                expiry_sec=60, max_trades=3, max_session_loss=Decimal("50"), budget=Decimal("50"),
                assets=[], scanner=True, min_payout=80)
    base.update(over)
    return base


def minutes(n: float) -> timedelta:
    return timedelta(minutes=n)
