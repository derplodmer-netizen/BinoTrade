"""Storage contract of the Trading Engine. Implemented by repositories/trading_sql.py (PostgreSQL) and
trading/memory_store.py (tests). Keeping the engine on this contract lets its safety rules be tested
without a database."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Protocol

from ..brokers.base import Opened, Settled

ACTIVE = ("running", "stopping")
FINAL = ("finished", "stopped", "failed", "expired")
OPEN_ORDER = ("pending", "sent", "unknown")


@dataclass
class SessionState:
    id: int
    user_id: int
    account: str
    broker_mode: str
    status: str
    stake: Decimal
    expiry_sec: int
    max_trades: int
    max_session_loss: Decimal
    budget: Decimal
    assets: list[int]
    scanner: bool
    min_payout: int
    started_at: datetime | None = None
    ends_at: datetime | None = None
    trades_done: int = 0
    wins: int = 0
    losses: int = 0
    refunds: int = 0
    pnl: Decimal = Decimal("0")
    stop_reason: str | None = None
    last_trade_at: datetime | None = None

    @property
    def session_loss(self) -> Decimal:
        return max(Decimal("0"), -self.pnl)


@dataclass
class OrderRow:
    id: int
    client_order_id: str
    user_id: int
    session_id: int | None
    signal_id: str | None
    account: str
    broker_mode: str
    asset_id: int
    symbol: str
    is_otc: bool
    direction: str
    stake: Decimal
    expiry_sec: int
    status: str
    broker_ref: str | None = None
    error: str | None = None
    trade_no: int | None = None
    managed_by: int | None = None


@dataclass
class TradeRow:
    id: int
    order_id: int
    session_id: int | None
    signal_id: str | None
    user_id: int
    account: str
    broker_mode: str
    source: str
    asset_id: int
    symbol: str
    direction: str
    stake: Decimal
    payout: int
    open_price: float
    opened_at: datetime
    expires_at: datetime
    broker_ref: str
    result: str = "pending"
    pnl: Decimal = Decimal("0")
    close_price: float | None = None
    extra: dict = field(default_factory=dict)


class TradingStore(Protocol):
    async def get_session(self, session_id: int) -> SessionState | None: ...
    async def set_session(self, session_id: int, **fields) -> None: ...
    async def add_event(self, session_id: int, etype: str, text: str) -> None: ...
    async def active_session_ids(self) -> list[int]: ...

    async def create_order(self, order: OrderRow) -> OrderRow: ...
    async def set_order(self, order_id: int, **fields) -> None: ...
    async def get_order(self, order_id: int) -> OrderRow | None: ...
    async def open_orders(self, user_id: int | None = None, *, session_id: int | None = None) -> list[OrderRow]: ...
    async def queued_signal_orders(self) -> list[OrderRow]: ...
    async def queued_managed_orders(self) -> list[OrderRow]: ...
    async def find_order_by_signal(self, signal_id: str) -> OrderRow | None: ...

    async def record_trade(self, order: OrderRow, opened: Opened, source: str) -> TradeRow: ...
    async def apply_result(self, trade_id: int, settled: Settled) -> bool: ...
    async def pending_trades(self, *, session_id: int | None = None, user_id: int | None = None,
                             orphans_only: bool = False) -> list[TradeRow]: ...
    async def trade_by_order(self, order_id: int) -> TradeRow | None: ...

    async def daily_loss(self, user_id: int, account: str, since: datetime) -> Decimal: ...
    async def last_trade_at(self, user_id: int) -> datetime | None: ...
    async def user_flags(self, user_id: int) -> tuple[bool, bool]: ...       # (blocked, kill_switch)
    async def signal_executable(self, signal_id: str, now: datetime) -> tuple[bool, str]: ...
    async def mark_signal(self, signal_id: str, status: str, note: str | None = None) -> None: ...
