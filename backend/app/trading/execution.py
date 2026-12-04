"""ExecutionManager: the only code path that sends an order to a broker.

Order of operations for every order (auto trade or accepted signal):
  1. RiskManager.check_order on fresh data (balance from the broker, realised losses from the database,
     kill switches, unresolved orders, frequency);
  2. the order row is written with status `sent` BEFORE the broker call (write-ahead);
  3. broker call:
       Opened          -> order `confirmed`, trade row recorded (unique per order and per broker ref)
       BrokerError     -> order `failed` (the broker did not open anything)
       BrokerFatal     -> order `failed`, the caller stops the session with the reason
       BrokerUncertain -> order `unknown`; nothing is re-sent; new orders of the user are blocked until
                          OrderReconciliation decides it.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Awaitable, Callable

from ..brokers.base import BrokerAdapter, BrokerError, BrokerFatal, BrokerUncertain, Opened, OrderRequest
from ..core.runtime_rules import Effective
from .ports import OrderRow, SessionState, TradeRow, TradingStore
from .risk import RiskContext, RiskDecision, RiskLimits, check_order

log = logging.getLogger("trading.execution")


@dataclass
class ExecResult:
    status: str                     # opened | refused | failed | fatal | uncertain
    order: OrderRow | None = None
    trade: TradeRow | None = None
    opened: Opened | None = None
    code: str = ""
    message: str = ""
    stop: bool = False


def day_start(now: datetime) -> datetime:
    return now.astimezone(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)


class ExecutionManager:
    def __init__(self, store: TradingStore, rules: Callable[[], Awaitable[Effective]],
                 real_allowed: Callable[[int], Awaitable[bool]], clock: Callable[[], datetime] | None = None) -> None:
        self.store = store
        self.rules = rules
        self.real_allowed = real_allowed
        self.clock = clock or (lambda: datetime.now(timezone.utc))

    def limits(self, eff: Effective, session: SessionState | None, user_daily_cap: Decimal | None = None) -> RiskLimits:
        daily = eff.max_daily_loss if user_daily_cap is None else min(eff.max_daily_loss, user_daily_cap)
        return RiskLimits(
            min_stake=eff.min_stake, max_stake=eff.max_stake, max_balance_share=eff.max_balance_share,
            max_daily_loss=daily,
            max_session_loss=(min(session.max_session_loss, eff.max_session_loss) if session else None),
            max_trades=(min(session.max_trades, eff.max_trades_per_session) if session else None),
            budget=session.budget if session else None,
            min_trade_interval_sec=eff.min_trade_interval_sec,
        )

    async def assess(self, adapter: BrokerAdapter, *, user_id: int, stake: Decimal, source: str,
                     session: SessionState | None, exclude_order: int | None = None,
                     duplicate: bool = False, user_daily_cap: Decimal | None = None) -> RiskDecision:
        eff = await self.rules()
        now = self.clock()
        blocked, kill = await self.store.user_flags(user_id)
        balance: Decimal | None
        connected = True
        try:
            balance = await adapter.balance(user_id)
        except BrokerFatal as exc:
            return RiskDecision(False, exc.reason, exc.message, True)
        except BrokerError:
            balance, connected = None, False
        # Orders sent to the broker without a known outcome block new orders; queued (pending) ones do not.
        open_orders = [o for o in await self.store.open_orders(user_id) if o.id != exclude_order and o.status != "pending"]
        try:
            broker_unresolved = await adapter.unresolved(user_id)
        except BrokerError:
            broker_unresolved, connected = True, False
        ctx = RiskContext(
            now=now, account=adapter.account, source=source, stake=stake, balance=balance,
            global_kill_switch=eff.global_kill_switch, user_kill_switch=kill and source in ("auto", "managed"),
            user_blocked=blocked,
            feature_enabled=(eff.auto_trading_enabled if source == "auto" else True if source == "managed"
                             else eff.signal_mode_enabled),
            real_enabled=eff.real_trading_enabled and await self.real_allowed(user_id),
            broker_connected=connected and adapter.supports_execution,
            unresolved_order=bool(open_orders) or broker_unresolved,
            daily_loss=await self.store.daily_loss(user_id, adapter.account, day_start(now)),
            session_loss=session.session_loss if session else Decimal("0"),
            trades_done=session.trades_done if session else 0,
            session_ends_at=session.ends_at if session else None,
            last_trade_at=await self.store.last_trade_at(user_id),
            duplicate=duplicate,
        )
        return check_order(self.limits(eff, session, user_daily_cap), ctx)

    async def execute(self, adapter: BrokerAdapter, order: OrderRow, *, source: str,
                      session: SessionState | None = None, user_daily_cap: Decimal | None = None) -> ExecResult:
        """`order` is either a fresh row (status pending) or a queued signal order. Never call twice for one row."""
        decision = await self.assess(adapter, user_id=order.user_id, stake=order.stake, source=source,
                                     session=session, exclude_order=order.id, user_daily_cap=user_daily_cap)
        if not decision.ok:
            await self.store.set_order(order.id, status="failed", error=f"risk:{decision.code}")
            return ExecResult("refused", order, code=decision.code, message=decision.message, stop=decision.stop)

        await self.store.set_order(order.id, status="sent")
        req = OrderRequest(user_id=order.user_id, client_order_id=order.client_order_id, asset_id=order.asset_id,
                           symbol=order.symbol, direction=order.direction, stake=order.stake,
                           expiry_sec=order.expiry_sec, session_id=order.session_id, trade_no=order.trade_no)
        try:
            opened = await adapter.open(req)
        except BrokerFatal as exc:
            await self.store.set_order(order.id, status="failed", error=f"{exc.reason}: {exc.message}"[:500])
            return ExecResult("fatal", order, code=exc.reason, message=exc.message, stop=True)
        except BrokerUncertain as exc:
            await self.store.set_order(order.id, status="unknown", error=exc.message[:500])
            log.warning("order %s uncertain: %s", order.client_order_id, exc.message)
            return ExecResult("uncertain", order, code="broker_uncertain", message=exc.message, stop=True)
        except BrokerError as exc:
            await self.store.set_order(order.id, status="failed", error=str(exc)[:500])
            return ExecResult("failed", order, code="broker_error", message=str(exc))
        await self.store.set_order(order.id, status="confirmed", broker_ref=opened.ref)
        trade = await self.store.record_trade(order, opened, source)
        return ExecResult("opened", order, trade=trade, opened=opened)


def opened_from_trade(t: TradeRow) -> Opened:
    return Opened(ref=t.broker_ref, open_price=t.open_price, open_ts=t.opened_at.timestamp(),
                  expiry_ts=t.expires_at.timestamp(), payout=t.payout, user_id=t.user_id, extra=dict(t.extra))


def settle_deadline(t: TradeRow, grace_sec: int = 180) -> datetime:
    return t.expires_at + timedelta(seconds=grace_sec)
