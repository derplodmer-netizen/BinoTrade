"""BinoDexBroker (ported from KAIRO VISION PRODUCTION; BinoTrade changes: imports, unified `trades` table name of
the broker mode column, market pairs allowed through the catalog flag). Logic of journaling, reconciliation and
the account kill switch is unchanged.

Original description: trades on BinoDex OTC pairs through the official Broker API, one instance per account
(DEMO: mode "bdx_demo"; REAL: mode "bdx_real", only when BINODEX_REAL_TRADING is on).

Contract (official broker-web, commit b571ff8):
  open   POST /broker/user/trades {asset_id, amount, action: up|down, duration (s), is_demo} -> OpenTrade
  list   GET  /broker/user/trades?status=open|closed&is_demo=&limit=&offset= -> {trades: [...]}
  result ClosedTrade.profit (>0 win, <0 loss, 0 refund), close_price, payout
There is no "close trade" call in broker-web: trades close by expiry only.

Safety rules implemented here:
  * One account per instance: every call states is_demo for this instance's account. A response or history
    row from the other account is never used; a trade reported on the other account disables this broker
    for the whole process (kill switch). Orders of the other account are never touched.
  * REAL account: server switch, the user's explicit risk acceptance, a per-trade stake cap and a daily
    loss limit are checked before the session and before every trade (RealGuard).
  * A trade is open only when BinoDex confirmed it (response, or history after a lost response).
  * Every request is journaled in binodex_orders BEFORE it is sent. A lost response is reconciled
    against BinoDex history; the trade is retried only when history proves it was not created.
    If that cannot be proven the session stops (BrokerUncertain) and nothing is re-sent.
  * One in-flight order per user: an unresolved order blocks new trades for that user.
"""
from __future__ import annotations

import asyncio
import logging
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import select

from ...core.db import session_scope
from ...models import BinoDexOrder
from ..base import (
    Broker,
    BrokerError,
    BrokerFatal,
    BrokerUncertain,
    OpenedTrade,
    SettledTrade,
)
from .errors import (
    BinoDexApiError,
    BinoDexBadResponse,
    BinoDexError,
    BinoDexRelinkRequired,
    BinoDexUnavailable,
    RealTradingBlocked,
)
from .market import BinoDexFeed, OtcCatalog, hub_key
from .types import BrokerTrade

log = logging.getLogger("binodex.broker")

MODE = "bdx_demo"
REAL_MODE = "bdx_real"
INFLIGHT = ("sending", "unknown")
# Rejections that a retry will not fix (matched against BinoDex's error.message).
_FATAL_WORDS = ("insufficient", "balance", "not enough", "disabled", "forbidden", "not allowed", "blocked",
                "недостаточно", "запрещ", "заблок")


@dataclass
class BinoDexOpened(OpenedTrade):
    asset_id: int = 0
    payout: int = 0
    order_id: int = 0
    user_id: int = 0


@dataclass
class BinoDexSettled(SettledTrade):
    profit_cents: int = 0
    payout: int = 0
    broker_trade_id: int = 0


def asset_of(provider_symbol: str) -> int:
    if not provider_symbol.startswith("bdx:"):
        raise BrokerError(f"not a BinoDex instrument: {provider_symbol}")
    return int(provider_symbol[4:])


def settled_from(trade: BrokerTrade) -> BinoDexSettled:
    profit = trade.profit or 0.0
    cents = int(round(profit * 100))
    result = "win" if cents > 0 else "loss" if cents < 0 else "refund"
    return BinoDexSettled(close_price=trade.close_price, result=result, profit_cents=cents,
                          payout=trade.payout, broker_trade_id=trade.id)


class BinoDexBroker(Broker):
    mode = MODE
    title = "BinoDex Demo"

    def __init__(self, accounts, catalog: OtcCatalog, feed: BinoDexFeed, client_id: str, stale_sec: float,
                 settle_timeout: float = 120.0, absent_after: float = 8.0,
                 reconcile_delays: tuple[float, ...] = (1.0, 3.0, 6.0, 10.0), sleep=asyncio.sleep, clock=time.time,
                 *, is_demo: bool = True, guard=None):
        if not isinstance(is_demo, bool):
            raise ValueError("is_demo must be stated explicitly")
        if not is_demo and guard is None:
            raise ValueError("the real account needs a RealGuard")
        self.is_demo = is_demo
        self.mode = MODE if is_demo else REAL_MODE
        self.title = "BinoDex Demo" if is_demo else "BinoDex Real"
        self.side = "demo" if is_demo else "real"
        self.guard = guard
        self.accounts = accounts
        self.client = accounts.client
        self.catalog = catalog
        self.feed = feed
        self.client_id = client_id
        self.stale_sec = stale_sec
        self.settle_timeout = settle_timeout
        self.absent_after = absent_after
        self.reconcile_delays = reconcile_delays
        self._sleep = sleep
        self._clock = clock
        self._rejects: dict[int, int] = {}
        self.disabled: str | None = None      # kill switch reason

    # ================================================================== venue info for the engine
    async def check_user(self, user_id: int) -> tuple[str, str] | None:
        """None when the user may start a session on this BinoDex account."""
        if self.disabled:
            return "broker_disabled", "Торговля через BinoDex остановлена администратором системы"
        if self.guard is not None:
            problem = await self.guard.check_user(user_id)
            if problem:
                return problem
        status = await self.accounts.status(user_id)
        if not status.linked:
            return "bdx_not_linked", "Подключи аккаунт BinoDex"
        if status.status != "active":
            return "bdx_relink", "Сессия BinoDex истекла — подключи аккаунт заново"
        r = await self.accounts.restrictions(user_id)
        if r is None or not r.can_trade:
            return "bdx_cannot_trade", "BinoDex запретил торговлю на этом аккаунте"
        if r.otc_disabled:
            return "bdx_otc_disabled", "На аккаунте BinoDex отключены OTC-пары"
        return None

    async def candidates(self, user_id: int) -> list[tuple[str, str, int]]:
        """(symbol, provider_symbol, payout) of OTC pairs tradable now, best payout first."""
        r = await self.accounts.restrictions(user_id)
        blocked = set(r.assets_disabled) if r else set()

        def collect():
            out = []
            for p in self.catalog.eligible():
                if p.symbol in blocked or str(p.id) in blocked:
                    continue
                if not self.feed.is_fresh(p.id, self.stale_sec):
                    continue
                out.append((p.symbol, hub_key(p.id), p.payout))
            return out
        out = collect()
        if not out:
            # Nothing fresh yet (just started, rate-limited, catalog old): load quotes now, then look again.
            await self.feed.ensure_ready()
            out = collect()
        return out

    def prices(self, provider_symbol: str, n: int = 300) -> list[float]:
        return self.feed.prices(asset_of(provider_symbol), n)

    def last_price(self, provider_symbol: str) -> float | None:
        return self.feed.last_price(asset_of(provider_symbol))

    async def balance_cents(self, user_id: int) -> int:
        """Available balance of this broker's BinoDex account. Demo and real are never mixed."""
        try:
            b = await self.accounts.balances(user_id)
        except BinoDexRelinkRequired as exc:
            raise BrokerFatal("bdx_relink", exc.message) from exc
        except BinoDexError as exc:
            raise BrokerError(f"BinoDex: {exc.message}") from exc
        return int(round(b[self.side]["available"] * 100))

    async def check_session(self, user_id: int, base_cents: int, knees: int, multiplier: float) -> tuple[str, str] | None:
        """Extra checks for a whole series before it starts (real account limits)."""
        if self.guard is None:
            return None
        return await self.guard.check_series(user_id, base_cents, knees, multiplier)

    # ================================================================== Broker interface
    async def open_trade(self, user_id, symbol, provider_symbol, direction, stake_cents, expiry_sec,
                         *, session_id: int | None = None, trade_no: int | None = None,
                         step: int | None = None, client_ref: str | None = None) -> BinoDexOpened:
        if self.disabled:
            raise BrokerFatal("broker_disabled", "Торговля через BinoDex остановлена")
        asset_id = asset_of(provider_symbol)
        action = "up" if direction == "buy" else "down"
        token = await self._preflight(user_id, asset_id, symbol, stake_cents, expiry_sec)
        await self._ensure_no_inflight(user_id)

        order_id, client_ref, sent_ts = await self._journal(user_id, session_id, trade_no, step, asset_id, symbol,
                                                            action, stake_cents, expiry_sec, client_ref)
        amount = stake_cents / 100
        try:
            try:
                trade = await self.client.open_trade(token, asset_id, amount, action, expiry_sec, client_ref,
                                                     is_demo=self.is_demo)
            except BinoDexApiError as exc:
                if not exc.is_auth:
                    raise
                # 401/403: the request was not executed. Retry once with a refreshed token.
                token = await self._token(user_id, force_refresh=True)
                trade = await self.client.open_trade(token, asset_id, amount, action, expiry_sec, client_ref,
                                                     is_demo=self.is_demo)
        except RealTradingBlocked as exc:
            self.disabled = "account_mismatch"
            await self._set_order(order_id, status="failed", error=f"ACCOUNT MISMATCH: {exc.message}")
            log.critical("BinoDex reported order %s on the wrong account (%s requested); %s trading disabled",
                         order_id, self.side, self.mode)
            raise BrokerFatal("broker_disabled", "BinoDex вернул сделку с другого счёта — торговля остановлена") from exc
        except BinoDexApiError as exc:
            await self._set_order(order_id, status="failed", error=f"{exc.status}: {exc.message}")
            raise self._rejection(user_id, exc) from exc
        except BinoDexRelinkRequired as exc:
            await self._set_order(order_id, status="failed", error="relink required")
            raise BrokerFatal("bdx_relink", exc.message) from exc
        except (BinoDexUnavailable, BinoDexBadResponse) as exc:
            # The request may have been executed: find out from history, never re-send blindly.
            log.warning("order %s: no usable answer (%s), reconciling with history", order_id, exc.message)
            await self._set_order(order_id, status="unknown", error=exc.message)
            trade = await self._reconcile(order_id)
            if trade is None:
                await self._set_order(order_id, status="failed", error=f"not created ({exc.message})")
                raise BrokerError("BinoDex не ответил, сделка не создана") from exc
        self._rejects.pop(user_id, None)
        return await self._confirm(order_id, trade, user_id)

    async def settle(self, provider_symbol: str, opened: OpenedTrade, direction: str) -> BinoDexSettled:
        """Result from BinoDex history. Raises BrokerUncertain when it is not visible in time."""
        trade_id = int(opened.ref)
        user_id = getattr(opened, "user_id", 0)
        wait = opened.expiry_ts + 1.5 - self._clock()
        if wait > 0:
            await self._sleep(wait)
        deadline = self._clock() + self.settle_timeout
        delay = 2.0
        while True:
            try:
                found = await self.find_closed(user_id, trade_id)
            except BinoDexRelinkRequired as exc:
                raise BrokerUncertain(f"результат сделки #{trade_id} недоступен: {exc.message}") from exc
            except BinoDexError as exc:
                log.info("settle %s: %s", trade_id, exc.message)
                found = None
            if found is not None:
                return settled_from(found)
            if self._clock() >= deadline:
                raise BrokerUncertain(f"BinoDex не показал результат сделки #{trade_id}")
            await self._sleep(delay)
            delay = min(delay * 1.5, 10.0)

    # ================================================================== reconciliation (used on restart too)
    async def find_closed(self, user_id: int, trade_id: int) -> BrokerTrade | None:
        token = await self._token(user_id)
        for offset in (0, 50):
            rows = await self.client.list_trades(token, "closed", is_demo=self.is_demo, limit=50, offset=offset)
            for t in rows:
                if t.id == trade_id and t.closed:
                    return t
            if len(rows) < 50:
                break
        return None

    async def resolve_order(self, order_id: int) -> BinoDexOrder | None:
        """Bring an in-flight/unknown order to confirmed or failed. Returns the order, or None if it
        still cannot be decided (BinoDex unreachable)."""
        try:
            trade = await self._reconcile(order_id)
        except BrokerUncertain:
            return None
        async with session_scope() as s:
            order = await s.get(BinoDexOrder, order_id)
            user_id = order.user_id
        if trade is None:
            await self._set_order(order_id, status="failed", error="not found in BinoDex history")
        else:
            await self._confirm(order_id, trade, user_id)
        async with session_scope() as s:
            return await s.get(BinoDexOrder, order_id)

    async def try_settle(self, user_id: int, trade_id: int) -> BinoDexSettled | None:
        """One history check, no waiting (background reconciliation)."""
        found = await self.find_closed(user_id, trade_id)
        return settled_from(found) if found is not None else None

    async def orphan_orders(self, session_id: int) -> list[dict]:
        """Confirmed BinoDex trades of this session that have no Kairo trade row yet.
        Unresolved orders are reconciled first; if that is impossible, BrokerUncertain stops the session."""
        from ...models import Trade
        async with session_scope() as s:
            ids = list((await s.execute(select(BinoDexOrder.id).where(
                BinoDexOrder.session_id == session_id, BinoDexOrder.is_demo == self.is_demo,
                BinoDexOrder.status.in_((*INFLIGHT, "confirmed")))
                .order_by(BinoDexOrder.id))).scalars())
        out: list[dict] = []
        for oid in ids:
            async with session_scope() as s:
                status = (await s.get(BinoDexOrder, oid)).status
            if status in INFLIGHT:
                order = await self.resolve_order(oid)
                if order is None:
                    raise BrokerUncertain("не удалось сверить незавершённую заявку BinoDex после перезапуска")
            async with session_scope() as s:
                order = await s.get(BinoDexOrder, oid)
                if order.status != "confirmed":
                    continue
                ref = str(order.broker_trade_id)
                known = (await s.execute(select(Trade.id).where(Trade.broker_ref == ref,
                                                                 Trade.broker_mode == self.mode))).first()
                if known:
                    continue
                out.append({"user_id": order.user_id, "trade_no": order.trade_no, "step": order.step,
                            "symbol": order.symbol, "direction": "buy" if order.action == "up" else "sell",
                            "stake_cents": order.amount_cents, "payout": order.payout or 0,
                            "open_price": order.open_price, "open_ts": order.open_ts, "expiry_ts": order.expiry_ts,
                            "ref": ref})
        return out

    async def order_by_ref(self, client_ref: str) -> BinoDexOrder | None:
        """Journal row of an engine order (BinoTrade). Unresolved rows are reconciled first; None = never journaled
        (the request was not sent). Raises BrokerUncertain when the row cannot be decided yet."""
        async with session_scope() as s:
            order = (await s.execute(select(BinoDexOrder).where(BinoDexOrder.client_ref == client_ref))).scalar()
            if order is None:
                return None
            oid, status = order.id, order.status
        if status in INFLIGHT:
            resolved = await self.resolve_order(oid)
            if resolved is None:
                raise BrokerUncertain("заявка BinoDex ещё не сверена с историей")
            return resolved
        async with session_scope() as s:
            return await s.get(BinoDexOrder, oid)

    async def unresolved_orders(self, user_id: int | None = None) -> list[int]:
        async with session_scope() as s:
            q = select(BinoDexOrder.id).where(BinoDexOrder.status.in_(INFLIGHT), BinoDexOrder.is_demo == self.is_demo)
            if user_id is not None:
                q = q.where(BinoDexOrder.user_id == user_id)
            return list((await s.execute(q.order_by(BinoDexOrder.id))).scalars())

    # ================================================================== internals
    async def _token(self, user_id: int, force_refresh: bool = False) -> str:
        try:
            return await self.accounts.access_token(user_id, force_refresh=force_refresh)
        except BinoDexRelinkRequired:
            raise
        except BinoDexError as exc:
            raise BinoDexUnavailable(exc.message) from exc

    async def _preflight(self, user_id: int, asset_id: int, symbol: str, stake_cents: int, expiry_sec: int) -> str:
        problem = await self.check_user(user_id)
        if problem:
            raise BrokerFatal(*problem)
        why = self.catalog.check(asset_id, expiry_sec)
        if why is not None:
            raise BrokerError(f"{symbol}: пара сейчас недоступна ({why.reason})")
        r = await self.accounts.restrictions(user_id)
        pair = self.catalog.get(asset_id)
        if r and pair and (pair.symbol in r.assets_disabled or str(asset_id) in r.assets_disabled):
            raise BrokerError(f"{symbol}: пара отключена для аккаунта")
        if not self.feed.is_fresh(asset_id, self.stale_sec):
            raise BrokerError(f"Нет свежих котировок BinoDex по {symbol}")
        try:
            token = await self._token(user_id)
            user = await self.client.get_user(token)
        except BinoDexRelinkRequired as exc:
            raise BrokerFatal("bdx_relink", exc.message) from exc
        except BinoDexApiError as exc:
            if exc.is_auth:
                token = await self._token(user_id, force_refresh=True)
                user = await self.client.get_user(token)
            else:
                raise BrokerError(f"BinoDex: {exc.message}") from exc
        except BinoDexError as exc:
            raise BrokerError(f"BinoDex: {exc.message}") from exc
        min_cents = int(round(user.min_trade_amount * 100))
        if stake_cents < min_cents:
            raise BrokerFatal("bdx_min_amount", f"Минимальная сумма сделки BinoDex — ${user.min_trade_amount:g}")
        side = user.demo if self.is_demo else user.real
        if int(round(side.available * 100)) < stake_cents:
            raise BrokerFatal("no_balance", "Недостаточно средств на демо-счёте BinoDex" if self.is_demo
                              else "Недостаточно средств на реальном счёте BinoDex")
        if self.guard is not None:
            problem = await self.guard.check_trade(user_id, stake_cents)
            if problem:
                raise BrokerFatal(*problem)
        return token

    async def _ensure_no_inflight(self, user_id: int) -> None:
        for oid in await self.unresolved_orders(user_id):
            order = await self.resolve_order(oid)
            if order is None:
                raise BrokerUncertain("предыдущая заявка BinoDex ещё не подтверждена")
            if order.status == "confirmed":
                # A trade exists that the engine did not record (crash right after confirmation).
                # Stop: the restart recovery attaches it to its session before anything new is sent.
                raise BrokerUncertain(f"найдена неучтённая сделка BinoDex #{order.broker_trade_id}")

    async def _journal(self, user_id, session_id, trade_no, step, asset_id, symbol, action, stake_cents, duration,
                       client_ref: str | None = None):
        # BinoTrade: the engine's client_order_id (a UUID) is reused as the journal reference, so a crash between
        # the broker's confirmation and the engine's own record can be resolved by that one key.
        client_ref = client_ref or str(uuid.uuid4())
        async with session_scope() as s:
            order = BinoDexOrder(client_ref=client_ref, user_id=user_id, session_id=session_id, trade_no=trade_no,
                                 step=step, asset_id=asset_id, symbol=symbol, action=action,
                                 amount_cents=stake_cents, duration=duration, is_demo=self.is_demo, status="sending",
                                 sent_at=datetime.fromtimestamp(self._clock(), timezone.utc))
            s.add(order)
            await s.flush()
            return order.id, client_ref, self._clock()

    async def _set_order(self, order_id: int, **fields) -> None:
        async with session_scope() as s:
            order = await s.get(BinoDexOrder, order_id)
            for k, v in fields.items():
                setattr(order, k, v)

    async def _confirm(self, order_id: int, trade: BrokerTrade, user_id: int) -> BinoDexOpened:
        async with session_scope() as s:
            order = await s.get(BinoDexOrder, order_id)
            open_ts = trade.open_ts or _aware(order.sent_at).timestamp()
            expiry_ts = trade.close_ts or (open_ts + order.duration)
            order.status, order.broker_trade_id = "confirmed", trade.id
            order.open_price, order.open_ts, order.expiry_ts, order.payout = trade.open_price, open_ts, expiry_ts, trade.payout
            order.error = None
            log.info("order %s confirmed: binodex trade %s %s %s $%.2f %ss payout %s%%", order_id, trade.id,
                     order.symbol, order.action, order.amount_cents / 100, order.duration, trade.payout)
        return BinoDexOpened(ref=str(trade.id), open_price=trade.open_price, open_ts=open_ts, expiry_ts=expiry_ts,
                             asset_id=trade.asset_id, payout=trade.payout, order_id=order_id, user_id=user_id)

    def _rejection(self, user_id: int, exc: BinoDexApiError) -> BrokerError:
        if exc.trading_not_enabled:
            # Broker API: trading is a separate grant, disabled by default, given by the Binodex team.
            log.warning("BinoDex refused a trade: trading is not enabled for this integration")
            return BrokerFatal("bdx_trading_disabled", "Торговля через API ещё не включена BinoDex для этого партнёра")
        msg = (exc.message or "").lower()
        n = self._rejects.get(user_id, 0) + 1
        self._rejects[user_id] = n
        if exc.status == 429:
            return BrokerError("BinoDex: слишком много запросов")
        if any(w in msg for w in _FATAL_WORDS) or n >= 3:
            self._rejects.pop(user_id, None)
            return BrokerFatal("broker_rejected", f"BinoDex отклонил сделку: {exc.message}")
        return BrokerError(f"BinoDex отклонил сделку: {exc.message}")

    async def _reconcile(self, order_id: int) -> BrokerTrade | None:
        """Find the order's trade in BinoDex history. None = proven not created.
        Raises BrokerUncertain when history cannot be read."""
        async with session_scope() as s:
            order = await s.get(BinoDexOrder, order_id)
            sent_ts = _aware(order.sent_at).timestamp()
            claimed = set((await s.execute(select(BinoDexOrder.broker_trade_id).where(
                BinoDexOrder.broker_trade_id.is_not(None), BinoDexOrder.id != order_id))).scalars())
            snapshot = (order.user_id, order.asset_id, order.action, order.amount_cents)
        user_id, asset_id, action, amount_cents = snapshot
        absent_proofs = 0
        last_error = None
        for delay in (0.0, *self.reconcile_delays):
            if delay:
                await self._sleep(delay)
            try:
                token = await self._token(user_id)
                rows = (await self.client.list_trades(token, "open", is_demo=self.is_demo, limit=50)
                        + await self.client.list_trades(token, "closed", is_demo=self.is_demo, limit=50))
            except BinoDexRelinkRequired as exc:
                raise BrokerUncertain(exc.message) from exc
            except BinoDexError as exc:
                last_error = exc.message
                continue
            match = self._match(rows, asset_id, action, amount_cents, sent_ts, claimed)
            if match is not None:
                return match
            if self._clock() - sent_ts >= self.absent_after:
                absent_proofs += 1
                if absent_proofs >= 2:
                    return None
        raise BrokerUncertain(f"не удалось сверить заявку с историей BinoDex ({last_error or 'нет данных'})")

    def _match(self, rows: list[BrokerTrade], asset_id: int, action: str, amount_cents: int, sent_ts: float,
               claimed: set[int]) -> BrokerTrade | None:
        best, best_gap = None, None
        for t in rows:
            if t.id in claimed or t.asset_id != asset_id or t.action != action:
                continue
            if t.is_demo is not None and t.is_demo != self.is_demo:
                continue
            if abs(int(round(t.amount * 100)) - amount_cents) > 0:
                continue
            if t.source not in (None, "api"):
                continue
            if t.broker_client_id not in (None, self.client_id):
                continue
            if t.open_ts is not None and not (sent_ts - 10 <= t.open_ts <= sent_ts + 90):
                continue
            gap = abs((t.open_ts or sent_ts) - sent_ts)
            if best is None or gap < best_gap:
                best, best_gap = t, gap
        return best


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
