"""SessionManager: runs one AUTO TRADE session from `running` to a final state.

Loop (one open trade at a time, fixed stake, no martingale):
  recover unresolved orders of the session -> settle its pending trades
  repeat:
    stop requested? time over? trade limit? kill switch?           -> finish
    scanner picks the strongest real signal among allowed assets   (none -> wait, keep scanning)
    ExecutionManager: RiskManager + write-ahead order + broker
    wait for the broker's result (BrokerUncertain -> finish `broker_uncertain`, reconciled later)
Three consecutive data/broker errors finish the session with `broker_unavailable`.
"""
from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import datetime, timezone
from typing import Awaitable, Callable

from ..brokers.base import BrokerAdapter, BrokerError, BrokerUncertain
from ..core.runtime_rules import Effective
from .execution import ExecutionManager
from .ports import OrderRow, TradingStore
from .reconciliation import OrderReconciliation
from .scanner import AssetScanner, filter_assets

log = logging.getLogger("trading.session")

MAX_CONSECUTIVE_ERRORS = 3

STOP_REASONS = {
    "completed": "Все сделки сессии выполнены",
    "user": "Остановлено пользователем",
    "session_time": "Время сессии истекло",
    "max_trades": "Достигнуто максимальное число сделок",
    "session_loss": "Достигнут лимит убытка сессии",
    "daily_loss": "Достигнут дневной лимит убытка",
    "budget": "Торговый бюджет сессии исчерпан",
    "no_balance": "Недостаточно средств на счёте",
    "balance_share": "Ставка больше допустимой доли баланса",
    "global_kill_switch": "Торговля остановлена администратором",
    "user_kill_switch": "Включён личный стоп торговли",
    "user_blocked": "Аккаунт ограничен администратором",
    "feature_disabled": "AUTO TRADE отключён администратором",
    "real_disabled": "Торговля на реальном счёте не разрешена",
    "unknown_account": "Неизвестный режим счёта",
    "broker_unavailable": "Нет связи с брокером — сессия остановлена",
    "broker_uncertain": "Брокер не подтвердил сделку — сессия остановлена, результат сверится автоматически",
    "unresolved_order": "Результат предыдущей заявки не подтверждён — сессия остановлена",
    "no_market": "Нет доступных инструментов с нужной выплатой",
    "error": "Внутренняя ошибка — сессия остановлена",
    "stake_too_small": "Ставка меньше минимальной",
    "stake_too_large": "Ставка больше лимита",
    "balance_unknown": "Баланс счёта недоступен",
    "broker_rejected": "Брокер отклонил сделку — сессия остановлена",
    "broker_disabled": "Торговля через Binodex остановлена",
    # codes of the ported BinoDexBroker / RealGuard
    "bdx_not_linked": "Аккаунт Binodex не подключён",
    "bdx_relink": "Сессия Binodex истекла — подключи аккаунт заново",
    "bdx_cannot_trade": "Binodex запретил торговлю на этом аккаунте",
    "bdx_otc_disabled": "На аккаунте Binodex отключены OTC-пары",
    "bdx_min_amount": "Сумма меньше минимальной для Binodex",
    "bdx_trading_disabled": "Торговля через API ещё не включена Binodex для этого партнёра",
    "real_not_accepted": "Условия торговли на реальном счёте не подтверждены",
    "real_not_allowed": "Торговля на реальном счёте пока открыта не всем",
    "real_stake_limit": "Ставка больше лимита для реального счёта",
    "real_daily_limit": "Достигнут дневной лимит убытка на реальном счёте",
}


def reason_text(code: str, fallback: str | None = None) -> str:
    return STOP_REASONS.get(code) or fallback or code


class SessionManager:
    def __init__(self, store: TradingStore, execution: ExecutionManager, reconcile: OrderReconciliation,
                 scanner: AssetScanner, rules: Callable[[], Awaitable[Effective]],
                 clock: Callable[[], datetime] | None = None, sleep=asyncio.sleep,
                 scan_interval: float = 15.0, error_pause: float = 5.0) -> None:
        self.store = store
        self.execution = execution
        self.reconcile = reconcile
        self.scanner = scanner
        self.rules = rules
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.sleep = sleep
        self.scan_interval = scan_interval
        self.error_pause = error_pause

    async def run(self, session_id: int, adapter: BrokerAdapter) -> str:
        # --- recovery of this session (restart, crash)
        await self.reconcile.resolve_orders(session_id=session_id)
        if await self.store.open_orders(session_id=session_id):
            return "unresolved_order"
        for t in await self.store.pending_trades(session_id=session_id):
            from .execution import opened_from_trade
            try:
                settled = await adapter.settle(opened_from_trade(t))
            except BrokerUncertain as exc:
                await self.store.add_event(session_id, "broker", exc.message)
                return "broker_uncertain"
            await self.store.apply_result(t.id, settled)

        errors = 0
        while True:
            s = await self.store.get_session(session_id)
            if s is None:
                return "error"
            now = self.clock()
            if s.status == "stopping":
                return "user"
            if s.ends_at and now >= s.ends_at:
                return "session_time"
            if s.trades_done >= s.max_trades:
                return "completed"
            eff = await self.rules()
            if eff.global_kill_switch:
                return "global_kill_switch"

            # --- choose the instrument and the signal
            try:
                assets = await adapter.assets(s.user_id, s.expiry_sec, max(s.min_payout, eff.min_asset_payout))
            except BrokerError as exc:
                errors += 1
                await self.store.add_event(session_id, "broker", f"Каталог недоступен: {exc}")
                if errors >= MAX_CONSECUTIVE_ERRORS:
                    return "broker_unavailable"
                await self.sleep(self.error_pause)
                continue
            candidates = filter_assets(assets, min_payout=max(s.min_payout, eff.min_asset_payout),
                                       expiry_sec=s.expiry_sec, disabled=eff.disabled_assets,
                                       only=None if s.scanner else s.assets)
            if not candidates:
                await self.store.add_event(session_id, "scan", "Нет доступных инструментов с нужной выплатой — жду")
                await self.sleep(self.scan_interval)
                continue
            best, reasons, data_errors = await self.scanner.best(adapter, candidates, s.expiry_sec,
                                                                 int(now.timestamp() * 1000))
            if data_errors and best is None and data_errors >= len(reasons):
                errors += 1
                if errors >= MAX_CONSECUTIVE_ERRORS:
                    return "broker_unavailable"
                await self.sleep(self.error_pause)
                continue
            if best is None:
                await self.sleep(self.scan_interval)
                continue

            # --- execute
            order = await self.store.create_order(OrderRow(
                id=0, client_order_id=str(uuid.uuid4()), user_id=s.user_id, session_id=session_id, signal_id=None,
                account=s.account, broker_mode=adapter.name, asset_id=best.asset.asset_id, symbol=best.asset.symbol,
                is_otc=best.asset.is_otc, direction=best.signal.direction, stake=s.stake, expiry_sec=s.expiry_sec,
                status="pending", trade_no=s.trades_done + 1))
            res = await self.execution.execute(adapter, order, source="auto", session=s)
            if res.status == "refused":
                if res.stop:
                    return res.code
                await self.sleep(self.error_pause)
                continue
            if res.status in ("fatal", "uncertain"):
                await self.store.add_event(session_id, "broker", res.message)
                return res.code or "broker_rejected"
            if res.status == "failed":
                errors += 1
                await self.store.add_event(session_id, "broker", f"Сделка не открыта: {res.message}")
                if errors >= MAX_CONSECUTIVE_ERRORS:
                    return "broker_unavailable"
                await self.sleep(self.error_pause)
                continue
            errors = 0
            await self.store.add_event(session_id, "trade",
                                       f"Открыта сделка {best.asset.symbol} {best.signal.direction.upper()} "
                                       f"${s.stake} на {s.expiry_sec // 60} мин (риск {best.signal.risk})")
            try:
                settled = await adapter.settle(res.opened)
            except BrokerUncertain as exc:
                await self.store.add_event(session_id, "broker", exc.message)
                return "broker_uncertain"
            await self.store.apply_result(res.trade.id, settled)

