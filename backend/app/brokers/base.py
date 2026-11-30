"""Broker abstraction used by the BinoTrade Trading Engine.

The first half keeps the exact classes of KAIRO VISION PRODUCTION (brokers/base.py + brokers/router.py)
so the ported BinoDexBroker works unchanged. The second half is the BinoTrade adapter contract.

Error semantics (from Kairo, kept):
  BrokerError      the trade was NOT opened; retrying later is safe
  BrokerFatal      the broker refused in a way retries will not fix; the session stops with `reason`
  BrokerUncertain  the broker MAY have acted; never retried blindly; the session stops and reconciles
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Protocol, runtime_checkable


# ============================================================================ Kairo classes (unchanged)
@dataclass
class OpenedTrade:
    ref: str
    open_price: float
    open_ts: float
    expiry_ts: float


@dataclass
class SettledTrade:
    close_price: float | None
    result: str  # win | loss | refund


class Broker:
    mode = "base"

    async def open_trade(self, user_id: int, symbol: str, provider_symbol: str, direction: str,
                         stake_cents: int, expiry_sec: int) -> OpenedTrade:
        raise NotImplementedError

    async def settle(self, provider_symbol: str, opened: OpenedTrade, direction: str) -> SettledTrade:
        raise NotImplementedError


class BrokerError(Exception):
    """Trade could not be opened (no quotes, market closed, ...)."""


class BrokerFatal(BrokerError):
    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason = reason
        self.message = message


class BrokerUncertain(Exception):
    """Deliberately NOT a BrokerError: a retry-on-BrokerError would otherwise open a second trade."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


# ============================================================================ BinoTrade adapter contract
@dataclass(frozen=True)
class AssetInfo:
    asset_id: int
    symbol: str
    type: str
    is_otc: bool
    payout: int | None            # None = the broker did not report a payout (never invented)
    min_expiry: int
    max_expiry: int
    open: bool
    tradable: bool
    reason: str | None = None


@dataclass(frozen=True)
class Candle:
    t: int          # open time, ms
    o: float
    h: float
    l: float        # noqa: E741
    c: float


@dataclass(frozen=True)
class OrderRequest:
    user_id: int
    client_order_id: str          # engine idempotency key
    asset_id: int
    symbol: str
    direction: str                # up | down
    stake: Decimal
    expiry_sec: int
    session_id: int | None = None
    trade_no: int | None = None


@dataclass
class Opened:
    ref: str
    open_price: float
    open_ts: float
    expiry_ts: float
    payout: int
    user_id: int
    extra: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Settled:
    result: str                   # win | loss | refund
    close_price: float | None
    pnl: Decimal                  # broker-reported profit (negative = loss)
    payout: int


@dataclass(frozen=True)
class Balances:
    demo: Decimal | None
    real: Decimal | None
    min_trade: Decimal


@runtime_checkable
class BrokerAdapter(Protocol):
    """What the engine needs from a broker. Implemented by BinodexAdapter and MockBrokerAdapter.
    Futures/Forex brokers will implement the same contract once an API is available."""
    name: str
    account: str                  # demo | real | mock
    supports_execution: bool

    async def check_user(self, user_id: int) -> tuple[str, str] | None: ...
    async def assets(self, user_id: int | None, expiry_sec: int, min_payout: int) -> list[AssetInfo]: ...
    async def candles(self, asset_id: int, interval: str, limit: int) -> list[Candle]: ...
    async def balance(self, user_id: int) -> Decimal: ...
    async def open(self, req: OrderRequest) -> Opened: ...
    async def settle(self, opened: Opened) -> Settled: ...
    async def try_settle(self, user_id: int, ref: str) -> Settled | None: ...
    async def unresolved(self, user_id: int) -> bool: ...
    async def recover(self, user_id: int, client_order_id: str) -> Opened | None: ...
    """recover(): the broker's view of an engine order after a crash. Opened = the trade exists;
    None = proven never created; raises BrokerUncertain when it cannot be decided yet."""
