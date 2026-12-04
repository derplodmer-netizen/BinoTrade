"""In-memory TradingStore with the same semantics as the SQL store (unique client order ids, idempotent
results, session counters updated together with the trade). Used by tests only."""
from __future__ import annotations

import itertools
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from ..brokers.base import Opened, Settled
from .ports import ACTIVE, OPEN_ORDER, OrderRow, SessionState, TradeRow


class MemoryTradingStore:
    def __init__(self) -> None:
        self.sessions: dict[int, SessionState] = {}
        self.events: dict[int, list[tuple[str, str]]] = {}
        self.orders: dict[int, OrderRow] = {}
        self.trades: dict[int, TradeRow] = {}
        self.signals: dict[str, dict] = {}
        self.flags: dict[int, tuple[bool, bool]] = {}
        self._oid = itertools.count(1)
        self._tid = itertools.count(1)
        self._sid = itertools.count(1)

    # ---------------------------------------------------------------- helpers for tests
    def add_session(self, **kw) -> SessionState:
        sid = next(self._sid)
        s = SessionState(id=sid, **kw)
        self.sessions[sid] = s
        self.events[sid] = []
        return s

    # ---------------------------------------------------------------- sessions
    async def get_session(self, session_id):
        s = self.sessions.get(session_id)
        return replace(s) if s else None

    async def set_session(self, session_id, **fields):
        s = self.sessions[session_id]
        for k, v in fields.items():
            if hasattr(s, k):
                setattr(s, k, v)

    async def add_event(self, session_id, etype, text):
        self.events.setdefault(session_id, []).append((etype, text))

    async def active_session_ids(self):
        return [s.id for s in self.sessions.values() if s.status in ACTIVE]

    # ---------------------------------------------------------------- orders
    async def create_order(self, order):
        if any(o.client_order_id == order.client_order_id for o in self.orders.values()):
            raise ValueError("duplicate client_order_id")
        o = replace(order, id=next(self._oid))
        self.orders[o.id] = o
        return replace(o)

    async def set_order(self, order_id, **fields):
        o = self.orders[order_id]
        for k, v in fields.items():
            setattr(o, k, v)

    async def get_order(self, order_id):
        o = self.orders.get(order_id)
        return replace(o) if o else None

    async def open_orders(self, user_id=None, *, session_id=None):
        return [replace(o) for o in self.orders.values() if o.status in OPEN_ORDER
                and (user_id is None or o.user_id == user_id) and (session_id is None or o.session_id == session_id)]

    async def queued_signal_orders(self):
        return [replace(o) for o in self.orders.values() if o.status == "pending" and o.signal_id]

    async def queued_managed_orders(self):
        return [replace(o) for o in self.orders.values() if o.status == "pending" and o.managed_by]

    async def find_order_by_signal(self, signal_id):
        for o in self.orders.values():
            if o.signal_id == signal_id:
                return replace(o)
        return None

    # ---------------------------------------------------------------- trades
    async def record_trade(self, order, opened: Opened, source):
        for t in self.trades.values():
            if t.order_id == order.id or (t.broker_ref == opened.ref and t.broker_mode == order.broker_mode):
                return replace(t)
        t = TradeRow(id=next(self._tid), order_id=order.id, session_id=order.session_id, signal_id=order.signal_id,
                     user_id=order.user_id, account=order.account, broker_mode=order.broker_mode, source=source,
                     asset_id=order.asset_id, symbol=order.symbol, direction=order.direction, stake=order.stake,
                     payout=opened.payout, open_price=opened.open_price,
                     opened_at=datetime.fromtimestamp(opened.open_ts, timezone.utc),
                     expires_at=datetime.fromtimestamp(opened.expiry_ts, timezone.utc), broker_ref=opened.ref)
        self.trades[t.id] = t
        if order.session_id:
            s = self.sessions[order.session_id]
            s.last_trade_at = t.opened_at
        return replace(t)

    async def apply_result(self, trade_id, settled: Settled):
        t = self.trades[trade_id]
        if t.result != "pending":
            return False
        t.result, t.pnl, t.close_price = settled.result, settled.pnl, settled.close_price
        if t.session_id:
            s = self.sessions[t.session_id]
            s.pnl += settled.pnl
            if settled.result == "win":
                s.wins += 1
                s.trades_done += 1
            elif settled.result == "loss":
                s.losses += 1
                s.trades_done += 1
            else:
                s.refunds += 1
        return True

    async def pending_trades(self, *, session_id=None, user_id=None, orphans_only=False):
        out = []
        for t in self.trades.values():
            if t.result != "pending":
                continue
            if session_id is not None and t.session_id != session_id:
                continue
            if user_id is not None and t.user_id != user_id:
                continue
            if orphans_only and t.session_id and self.sessions[t.session_id].status in ACTIVE:
                continue
            out.append(replace(t))
        return out

    async def trade_by_order(self, order_id):
        for t in self.trades.values():
            if t.order_id == order_id:
                return replace(t)
        return None

    # ---------------------------------------------------------------- risk inputs
    async def daily_loss(self, user_id, account, since):
        pnl = sum((t.pnl for t in self.trades.values() if t.user_id == user_id and t.account == account
                   and t.opened_at >= since and t.result in ("win", "loss", "refund")), Decimal("0"))
        return max(Decimal("0"), -pnl)

    async def last_trade_at(self, user_id):
        ts = [t.opened_at for t in self.trades.values() if t.user_id == user_id]
        return max(ts) if ts else None

    async def user_flags(self, user_id):
        return self.flags.get(user_id, (False, False))

    # ---------------------------------------------------------------- signals
    async def signal_executable(self, signal_id, now):
        sig = self.signals.get(signal_id)
        if sig is None:
            return False, "Сигнал не найден"
        if sig["status"] != "ACCEPTED":
            return False, "Сигнал не принят"
        if now > sig["expires_at"] + timedelta(seconds=2):
            return False, "Срок действия сигнала истёк"
        return True, ""

    async def mark_signal(self, signal_id, status, note=None):
        if signal_id in self.signals:
            self.signals[signal_id]["status"] = status
