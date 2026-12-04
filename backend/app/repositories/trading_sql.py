"""PostgreSQL implementation of trading.ports.TradingStore."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from ..brokers.base import Opened, Settled
from ..core.db import session_scope
from ..models import Signal, SignalHistory, Trade, TradeOrder, TradeSession, User, utcnow
from ..trading.ports import ACTIVE, OPEN_ORDER, OrderRow, SessionState, TradeRow

ORDER_FIELDS = {"status", "broker_ref", "error"}
SESSION_FIELDS = {"status", "stop_reason", "finished_at", "started_at", "ends_at", "notified"}


def _aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _session(r: TradeSession) -> SessionState:
    cfg = r.config or {}
    return SessionState(id=r.id, user_id=r.user_id, account=r.account, broker_mode=r.broker_mode, status=r.status,
                        stake=Decimal(r.stake), expiry_sec=r.expiry_sec, max_trades=r.max_trades,
                        max_session_loss=Decimal(r.max_session_loss), budget=Decimal(r.budget),
                        assets=list(cfg.get("assets") or []), scanner=bool(cfg.get("scanner", True)),
                        min_payout=int(cfg.get("min_payout", 80)), started_at=_aware(r.started_at),
                        ends_at=_aware(r.ends_at), trades_done=r.trades_done, wins=r.wins, losses=r.losses,
                        refunds=r.refunds, pnl=Decimal(r.pnl), stop_reason=r.stop_reason,
                        last_trade_at=_aware(r.last_trade_at))


def _order(r: TradeOrder) -> OrderRow:
    return OrderRow(id=r.id, client_order_id=r.client_order_id, user_id=r.user_id, session_id=r.session_id,
                    signal_id=r.signal_id, account=r.account, broker_mode=r.broker_mode, asset_id=r.asset_id,
                    symbol=r.symbol, is_otc=r.is_otc, direction=r.direction, stake=Decimal(r.stake),
                    expiry_sec=r.expiry_sec, status=r.status, broker_ref=r.broker_ref, error=r.error,
                    trade_no=r.trade_no, managed_by=r.managed_by)


def _trade(r: Trade) -> TradeRow:
    return TradeRow(id=r.id, order_id=r.order_id, session_id=r.session_id, signal_id=r.signal_id, user_id=r.user_id,
                    account=r.account, broker_mode=r.broker_mode, source=r.source, asset_id=r.asset_id,
                    symbol=r.symbol, direction=r.direction, stake=Decimal(r.stake), payout=r.payout,
                    open_price=float(r.open_price or 0), opened_at=_aware(r.opened_at), expires_at=_aware(r.expires_at),
                    broker_ref=r.broker_ref, result=r.result, pnl=Decimal(r.pnl),
                    close_price=float(r.close_price) if r.close_price is not None else None)


def _event(sess: TradeSession, etype: str, text: str) -> None:
    events = list(sess.events or [])
    events.append({"ts": utcnow().timestamp(), "type": etype, "text": text})
    sess.events = events[-200:]


class SqlTradingStore:
    # ---------------------------------------------------------------- sessions
    async def get_session(self, session_id):
        async with session_scope() as s:
            r = await s.get(TradeSession, session_id)
            return _session(r) if r else None

    async def set_session(self, session_id, **fields):
        async with session_scope() as s:
            r = await s.get(TradeSession, session_id, with_for_update=True)
            for k, v in fields.items():
                if k in SESSION_FIELDS:
                    setattr(r, k, v)

    async def add_event(self, session_id, etype, text):
        async with session_scope() as s:
            r = await s.get(TradeSession, session_id, with_for_update=True)
            if r is not None:
                _event(r, etype, text)

    async def active_session_ids(self):
        async with session_scope() as s:
            return list((await s.execute(select(TradeSession.id).where(TradeSession.status.in_(ACTIVE))
                                         .order_by(TradeSession.id))).scalars())

    # ---------------------------------------------------------------- orders
    async def create_order(self, order):
        async with session_scope() as s:
            r = TradeOrder(client_order_id=order.client_order_id, user_id=order.user_id, session_id=order.session_id,
                           signal_id=order.signal_id, account=order.account, broker_mode=order.broker_mode,
                           asset_id=order.asset_id, symbol=order.symbol, is_otc=order.is_otc, trade_no=order.trade_no,
                           direction=order.direction, stake=order.stake, expiry_sec=order.expiry_sec,
                           status=order.status)
            s.add(r)
            await s.flush()
            return _order(r)

    async def set_order(self, order_id, **fields):
        async with session_scope() as s:
            r = await s.get(TradeOrder, order_id, with_for_update=True)
            for k, v in fields.items():
                if k in ORDER_FIELDS:
                    setattr(r, k, v)

    async def get_order(self, order_id):
        async with session_scope() as s:
            r = await s.get(TradeOrder, order_id)
            return _order(r) if r else None

    async def open_orders(self, user_id=None, *, session_id=None):
        q = select(TradeOrder).where(TradeOrder.status.in_(OPEN_ORDER))
        if user_id is not None:
            q = q.where(TradeOrder.user_id == user_id)
        if session_id is not None:
            q = q.where(TradeOrder.session_id == session_id)
        async with session_scope() as s:
            return [_order(r) for r in (await s.execute(q.order_by(TradeOrder.id))).scalars()]

    async def queued_signal_orders(self):
        async with session_scope() as s:
            rows = (await s.execute(select(TradeOrder).where(TradeOrder.status == "pending",
                                                             TradeOrder.signal_id.is_not(None))
                                    .order_by(TradeOrder.id).limit(50))).scalars()
            return [_order(r) for r in rows]

    async def queued_managed_orders(self):
        async with session_scope() as s:
            rows = (await s.execute(select(TradeOrder).where(TradeOrder.status == "pending",
                                                             TradeOrder.managed_by.is_not(None))
                                    .order_by(TradeOrder.id).limit(50))).scalars()
            return [_order(r) for r in rows]

    async def find_order_by_signal(self, signal_id):
        async with session_scope() as s:
            r = (await s.execute(select(TradeOrder).where(TradeOrder.signal_id == signal_id))).scalar()
            return _order(r) if r else None

    # ---------------------------------------------------------------- trades
    async def record_trade(self, order, opened: Opened, source):
        async with session_scope() as s:
            existing = (await s.execute(select(Trade).where(
                (Trade.order_id == order.id) | ((Trade.broker_mode == order.broker_mode)
                                                & (Trade.broker_ref == opened.ref))))).scalar()
            if existing:
                return _trade(existing)
            opened_at = datetime.fromtimestamp(opened.open_ts, timezone.utc)
            r = Trade(order_id=order.id, session_id=order.session_id, signal_id=order.signal_id, user_id=order.user_id,
                      account=order.account, broker_mode=order.broker_mode, source=source, asset_id=order.asset_id,
                      symbol=order.symbol, is_otc=order.is_otc, direction=order.direction, stake=order.stake,
                      payout=opened.payout, open_price=Decimal(str(opened.open_price)), opened_at=opened_at,
                      expires_at=datetime.fromtimestamp(opened.expiry_ts, timezone.utc), broker_ref=opened.ref)
            s.add(r)
            if order.session_id:
                sess = await s.get(TradeSession, order.session_id, with_for_update=True)
                sess.last_trade_at = opened_at
            try:
                await s.flush()
            except IntegrityError:
                await s.rollback()
                async with session_scope() as s2:
                    again = (await s2.execute(select(Trade).where(Trade.order_id == order.id))).scalar()
                    return _trade(again)
            return _trade(r)

    async def apply_result(self, trade_id, settled: Settled):
        async with session_scope() as s:
            t = await s.get(Trade, trade_id, with_for_update=True)
            if t is None or t.result != "pending":
                return False
            t.result, t.pnl, t.closed_at = settled.result, settled.pnl, utcnow()
            t.close_price = Decimal(str(settled.close_price)) if settled.close_price is not None else None
            if settled.payout:
                t.payout = settled.payout
            if t.session_id:
                sess = await s.get(TradeSession, t.session_id, with_for_update=True)
                sess.pnl = Decimal(sess.pnl) + settled.pnl
                if settled.result == "win":
                    sess.wins += 1
                    sess.trades_done += 1
                elif settled.result == "loss":
                    sess.losses += 1
                    sess.trades_done += 1
                else:
                    sess.refunds += 1
                _event(sess, "result", f"{t.symbol}: {settled.result.upper()} {settled.pnl:+}")
            return True

    async def pending_trades(self, *, session_id=None, user_id=None, orphans_only=False):
        q = select(Trade).where(Trade.result == "pending")
        if session_id is not None:
            q = q.where(Trade.session_id == session_id)
        if user_id is not None:
            q = q.where(Trade.user_id == user_id)
        if orphans_only:
            active = select(TradeSession.id).where(TradeSession.status.in_(ACTIVE))
            q = q.where((Trade.session_id.is_(None)) | (Trade.session_id.not_in(active)))
        async with session_scope() as s:
            return [_trade(r) for r in (await s.execute(q.order_by(Trade.id).limit(200))).scalars()]

    async def trade_by_order(self, order_id):
        async with session_scope() as s:
            r = (await s.execute(select(Trade).where(Trade.order_id == order_id))).scalar()
            return _trade(r) if r else None

    # ---------------------------------------------------------------- risk inputs
    async def daily_loss(self, user_id, account, since):
        async with session_scope() as s:
            pnl = (await s.execute(select(func.coalesce(func.sum(Trade.pnl), 0)).where(
                Trade.user_id == user_id, Trade.account == account, Trade.opened_at >= since,
                Trade.result.in_(("win", "loss", "refund"))))).scalar_one()
        return max(Decimal("0"), -Decimal(pnl))

    async def last_trade_at(self, user_id):
        async with session_scope() as s:
            return _aware((await s.execute(select(func.max(Trade.opened_at)).where(Trade.user_id == user_id))).scalar())

    async def user_flags(self, user_id):
        async with session_scope() as s:
            u = await s.get(User, user_id)
            return (True, True) if u is None else (bool(u.is_blocked), bool(u.kill_switch))

    # ---------------------------------------------------------------- signals
    async def signal_executable(self, signal_id, now):
        async with session_scope() as s:
            sig = await s.get(Signal, signal_id)
            if sig is None:
                return False, "Сигнал не найден"
            if sig.status != "ACCEPTED":
                return False, "Сигнал не принят"
            decided = _aware(sig.decided_at)
            if decided is None or decided > _aware(sig.expires_at):
                return False, "Срок действия сигнала истёк"
            # the queue is processed every second; anything older than the window plus 3 s is stale
            if now > _aware(sig.expires_at) + timedelta(seconds=3):
                return False, "Срок действия сигнала истёк"
            return True, ""

    async def mark_signal(self, signal_id, status, note=None):
        async with session_scope() as s:
            sig = await s.get(Signal, signal_id, with_for_update=True)
            if sig is None:
                return
            sig.status = status
            s.add(SignalHistory(signal_id=signal_id, status=status, note=(note or "")[:500]))
