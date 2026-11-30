"""AUTO TRADE sessions: preview (confirmation screen), start, stop, personal kill switch, session report."""
from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import select

from ..brokers.base import BrokerError, BrokerFatal
from ..core.db import session_scope
from ..models import TradeSession, TradingSettings, User, utcnow
from ..tokens.service import InsufficientTokens
from ..trading.ports import ACTIVE
from ..trading.risk import RiskLimits, validate_session_config
from ..trading.session_manager import reason_text
from .users import add_activity, anon_name

log = logging.getLogger("sessions")


class SessionError(Exception):
    def __init__(self, code: str, message: str, status: int = 400, details: list | None = None) -> None:
        super().__init__(message)
        self.code, self.message, self.status, self.details = code, message, status, details or []


@dataclass
class SessionForm:
    account: str
    stake: Decimal
    expiry_sec: int
    max_trades: int
    max_session_loss: Decimal
    budget: Decimal
    duration_sec: int
    assets: list[int]
    scanner: bool


async def preview(c, user_id: int, f: SessionForm) -> dict:
    """Everything the confirmation screen must show; raises SessionError when the form cannot be started."""
    eff = await c.runtime.effective()
    if not eff.auto_trading_enabled or eff.global_kill_switch:
        raise SessionError("feature_disabled", "AUTO TRADE отключён администратором", 403)
    adapter = c.adapters.get(f.account)
    if adapter is None:
        raise SessionError("account_unavailable", "Этот счёт недоступен", 409)
    if f.account == "real" and not eff.real_trading_enabled:
        raise SessionError("real_disabled", "Торговля на реальном счёте выключена", 403)
    if f.expiry_sec not in eff.allowed_expiries:
        raise SessionError("bad_expiry", "Эта экспирация недоступна")
    limits = RiskLimits(min_stake=eff.min_stake, max_stake=eff.max_stake, max_balance_share=eff.max_balance_share,
                        max_daily_loss=eff.max_daily_loss, max_session_loss=eff.max_session_loss,
                        max_trades=eff.max_trades_per_session, budget=None,
                        min_trade_interval_sec=eff.min_trade_interval_sec)
    errs = validate_session_config(limits, stake=f.stake, max_trades=f.max_trades, session_loss=f.max_session_loss,
                                   budget=f.budget, duration_sec=f.duration_sec,
                                   max_trades_cap=eff.max_trades_per_session, max_duration=eff.max_session_duration,
                                   max_session_loss_cap=eff.max_session_loss)
    if not f.scanner and not f.assets:
        errs.append("Выбери актив или включи сканер")
    if errs:
        raise SessionError("bad_config", errs[0], details=errs)
    problem = await adapter.check_user(user_id)
    if problem:
        raise SessionError(problem[0], problem[1], 409)
    try:
        balance = await adapter.balance(user_id)
    except BrokerFatal as exc:
        raise SessionError(exc.reason, exc.message, 409) from exc
    except BrokerError as exc:
        raise SessionError("broker_unavailable", f"Баланс недоступен: {exc}", 503) from exc
    if balance < f.stake:
        raise SessionError("no_balance", "Недостаточно средств на счёте", 409)
    if f.account == "real" and c.guard is not None:
        n = min(f.max_trades, max(1, math.ceil(f.max_session_loss / f.stake)))
        problem = await c.guard.check_series(user_id, int(f.stake * 100), n, 1.0)
        if problem:
            raise SessionError(problem[0], problem[1], 409)
    try:
        catalog = await adapter.assets(user_id, f.expiry_sec, eff.min_asset_payout)
    except BrokerError as exc:
        raise SessionError("broker_unavailable", f"Каталог недоступен: {exc}", 503) from exc
    from ..trading.scanner import filter_assets
    allowed = filter_assets(catalog, min_payout=eff.min_asset_payout, expiry_sec=f.expiry_sec,
                            disabled=eff.disabled_assets, only=None if f.scanner else f.assets)
    if not f.scanner and not allowed:
        raise SessionError("no_assets", f"Выбранные активы сейчас недоступны или выплата ниже {eff.min_asset_payout}%", 409)
    return {
        "account": f.account, "account_title": {"demo": "DEMO", "real": "REAL", "mock": "MOCK (тестовые данные)"}[f.account],
        "balance": str(balance), "stake": str(f.stake), "expiry_sec": f.expiry_sec, "max_trades": f.max_trades,
        "max_session_loss": str(f.max_session_loss), "budget": str(f.budget),
        "max_daily_loss": str(eff.max_daily_loss), "duration_min": f.duration_sec // 60,
        "scanner": f.scanner, "min_payout": eff.min_asset_payout,
        "assets": [{"asset_id": a.asset_id, "symbol": a.symbol, "payout": a.payout} for a in allowed[:30]],
        "token_cost": eff.auto_trade_token_cost, "martingale": False,
        "real_warning": ("Сделки будут открываться на РЕАЛЬНОМ счёте реальными деньгами. Результат не гарантирован."
                         if f.account == "real" else None),
    }


async def start(c, user_id: int, f: SessionForm, idempotency_key: str, real_confirmed: bool) -> dict:
    async with session_scope() as s:
        existing = (await s.execute(select(TradeSession).where(TradeSession.idempotency_key == f"{user_id}:{idempotency_key}"))).scalar()
        if existing:
            return session_view(existing)
        u = await s.get(User, user_id)
        if u is None or u.is_blocked:
            raise SessionError("user_blocked", "Аккаунт ограничен", 403)
        if u.kill_switch:
            raise SessionError("user_kill_switch", "Включён личный стоп торговли — выключи его в профиле", 409)
        active = (await s.execute(select(TradeSession.id).where(TradeSession.user_id == user_id,
                                                                TradeSession.status.in_(ACTIVE)))).scalar()
        if active:
            raise SessionError("busy", "У тебя уже идёт сессия", 409)
    if f.account == "real" and not real_confirmed:
        raise SessionError("real_confirm_required", "Подтверди торговлю на реальном счёте", 400)
    pv = await preview(c, user_id, f)
    eff = await c.runtime.effective()
    adapter = c.adapters[f.account]
    key = f"{user_id}:{idempotency_key}"
    try:
        await c.tokens.spend(user_id, eff.auto_trade_token_cost, "auto_trade", key)
    except InsufficientTokens as exc:
        raise SessionError("no_tokens", f"Для запуска нужно {eff.auto_trade_token_cost} ток., на балансе {exc.balance}", 402) from exc
    now = utcnow()
    async with session_scope() as s:
        sess = TradeSession(user_id=user_id, market="options", account=f.account, broker_mode=adapter.name,
                            status="running", config={**pv, "assets": f.assets, "scanner": f.scanner,
                                                      "min_payout": eff.min_asset_payout},
                            stake=f.stake, expiry_sec=f.expiry_sec, max_trades=f.max_trades,
                            max_session_loss=f.max_session_loss, budget=f.budget, duration_sec=f.duration_sec,
                            tokens_charged=eff.auto_trade_token_cost, idempotency_key=key, started_at=now,
                            ends_at=now + timedelta(seconds=f.duration_sec),
                            events=[{"ts": now.timestamp(), "type": "start", "text": "Сессия запущена"}])
        s.add(sess)
        ts = await s.get(TradingSettings, user_id)
        if ts is None:
            ts = TradingSettings(user_id=user_id)
            s.add(ts)
        ts.account, ts.stake, ts.expiry_sec, ts.max_trades = f.account, f.stake, f.expiry_sec, f.max_trades
        ts.max_session_loss, ts.budget, ts.duration_sec = f.max_session_loss, f.budget, f.duration_sec
        ts.assets, ts.scanner = f.assets, f.scanner
        await s.flush()
        view = session_view(sess)
    await add_activity("session_start", f"{anon_name(user_id)} запустил AUTO TRADE", user_id=user_id,
                       is_demo=f.account != "real")
    log.info("session %s started by %s on %s", view["id"], user_id, f.account)
    return view


async def stop(user_id: int, session_id: int) -> dict:
    async with session_scope() as s:
        sess = await s.get(TradeSession, session_id, with_for_update=True)
        if sess is None or sess.user_id != user_id:
            raise SessionError("not_found", "Сессия не найдена", 404)
        if sess.status == "running":
            sess.status = "stopping"
            sess.events = list(sess.events or []) + [{"ts": utcnow().timestamp(), "type": "stop_requested",
                                                      "text": "Остановка: открытая сделка доиграет, новых не будет"}]
        return session_view(sess)


async def kill_user(user_id: int, on: bool) -> int:
    async with session_scope() as s:
        u = await s.get(User, user_id, with_for_update=True)
        u.kill_switch = on
        n = 0
        if on:
            rows = (await s.execute(select(TradeSession).where(TradeSession.user_id == user_id,
                                                               TradeSession.status == "running"))).scalars()
            for sess in rows:
                sess.status = "stopping"
                n += 1
    return n


def session_view(sess: TradeSession) -> dict:
    return {"id": sess.id, "account": sess.account, "status": sess.status, "stake": str(sess.stake),
            "expiry_sec": sess.expiry_sec, "max_trades": sess.max_trades, "max_session_loss": str(sess.max_session_loss),
            "budget": str(sess.budget), "trades_done": sess.trades_done, "wins": sess.wins, "losses": sess.losses,
            "refunds": sess.refunds, "pnl": str(sess.pnl), "stop_reason": sess.stop_reason,
            "stop_text": reason_text(sess.stop_reason) if sess.stop_reason else None,
            "events": list(sess.events or [])[-50:], "started_at": sess.started_at.isoformat() if sess.started_at else None,
            "ends_at": sess.ends_at.isoformat() if sess.ends_at else None,
            "finished_at": sess.finished_at.isoformat() if sess.finished_at else None,
            "config": {k: v for k, v in (sess.config or {}).items() if k in ("assets", "scanner", "min_payout",
                                                                             "duration_min", "account_title")}}


def report_text(app_name: str, sess: TradeSession) -> str:
    done = sess.wins + sess.losses
    wr = f"{sess.wins / done * 100:.1f}%" if done else "—"
    dur = ""
    if sess.started_at and sess.finished_at:
        mins = int((sess.finished_at - sess.started_at).total_seconds() // 60)
        dur = f"{mins // 60} ч {mins % 60} мин" if mins >= 60 else f"{mins} мин"
    mode = {"demo": "DEMO", "real": "REAL", "mock": "MOCK (тестовые данные)"}.get(sess.account, sess.account)
    pnl = Decimal(sess.pnl)
    return (f"<b>{app_name} — Session Report</b>\n\nMode: {mode}\nTrades: {done}\nWins: {sess.wins}\n"
            f"Losses: {sess.losses}\n" + (f"Refunds: {sess.refunds}\n" if sess.refunds else "") +
            f"Win Rate: {wr}\nSession result: {'+' if pnl >= 0 else ''}{pnl} USD\nDuration: {dur or '—'}\n\n"
            f"Причина остановки: {reason_text(sess.stop_reason or 'completed')}")
