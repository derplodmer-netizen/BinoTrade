"""/market, /options, /signals, /trading, /sessions, /futures, /forex"""
from __future__ import annotations

import time
import uuid
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, Header, Query
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select

from ...brokers.base import BrokerError
from ...core.db import session_scope
from ...models import TradeOrder, TradeSession, TradingSettings
from ...services import sessions as session_svc
from ...services import signals as signal_svc
from ...trading.ports import ACTIVE
from ..deps import ApiError, Principal, container, idempotent, member, rate_limited

router = APIRouter()


def _market(c):
    if c.market is None:
        raise ApiError("no_market", "Источник котировок не настроен (нужен Binodex или MOCK_MODE)", 503)
    return c.market


# ------------------------------------------------------------------ market data
@router.get("/market/config", tags=["market"])
async def market_config(p: Principal = Depends(member), c=Depends(container)):
    eff = await c.runtime.effective()
    return {"expiries": list(eff.allowed_expiries), "default_expiry": eff.default_expiry,
            "min_payout": eff.min_asset_payout, "decision_window": eff.signal_decision_window,
            "min_stake": str(eff.min_stake), "max_stake": str(eff.max_stake),
            "max_trades_per_session": eff.max_trades_per_session, "max_session_duration": eff.max_session_duration,
            "max_session_loss": str(eff.max_session_loss), "max_daily_loss": str(eff.max_daily_loss),
            "accounts": sorted(c.adapters), "mode": c.mode, "allow_market_trading": c.settings.binodex_allow_market_pairs,
            "signal_mode": eff.signal_mode_enabled, "auto_trading": eff.auto_trading_enabled,
            "real_trading": eff.real_trading_enabled, "kill_switch": eff.global_kill_switch}


@router.get("/market/assets", tags=["market"])
async def market_assets(p: Principal = Depends(rate_limited("assets", "60/minute")), c=Depends(container),
                        expiry: int | None = None, group: Literal["all", "otc", "official", "crypto"] = "all",
                        only_eligible: bool = True):
    """Broker catalog with payouts as reported by the broker. Filter MIN_ASSET_PAYOUT applies when only_eligible."""
    eff = await c.runtime.effective()
    exp = expiry or eff.default_expiry
    try:
        assets = await _market(c).assets(None, exp, eff.min_asset_payout)
    except BrokerError as exc:
        raise ApiError("broker_unavailable", f"Каталог недоступен: {exc}", 503) from exc
    out = []
    for a in assets:
        if group == "otc" and not a.is_otc or group == "official" and a.is_otc or group == "crypto" and a.type != "cryptocurrency":
            continue
        payout_ok = a.payout is not None and a.payout >= eff.min_asset_payout
        if only_eligible and not payout_ok:
            continue
        out.append({"asset_id": a.asset_id, "symbol": a.symbol, "type": a.type, "is_otc": a.is_otc,
                    "payout": a.payout, "open": a.open, "tradable": a.tradable and payout_ok
                    and str(a.asset_id) not in eff.disabled_assets,
                    "reason": a.reason or (None if payout_ok else "payout"), "min_expiry": a.min_expiry,
                    "max_expiry": a.max_expiry})
    return {"expiry": exp, "min_payout": eff.min_asset_payout, "items": out}


@router.get("/market/candles", tags=["market"])
async def market_candles(asset_id: int, interval: Literal["5s", "1m"] = "1m",
                         limit: int = Query(120, ge=10, le=300),
                         p: Principal = Depends(rate_limited("candles", "120/minute")), c=Depends(container)):
    try:
        candles = await _market(c).candles(asset_id, interval, limit)
    except BrokerError as exc:
        raise ApiError("broker_unavailable", f"Котировки недоступны: {exc}", 503) from exc
    return {"asset_id": asset_id, "interval": interval, "server_time": int(time.time() * 1000),
            "candles": [[k.t, k.o, k.h, k.l, k.c] for k in candles]}


# ------------------------------------------------------------------ signals (OPTIONS Signal Mode)
class SignalRequest(BaseModel):
    asset_id: int | None = None          # None = automatic scanner
    expiry_sec: int = 60
    market: Literal["otc", "official"] | None = None   # scanner scope: OTC pairs or official quotes


@router.post("/signals/options", tags=["signals"])
async def request_signal(body: SignalRequest, p: Principal = Depends(rate_limited("signal", "20/minute")),
                         c=Depends(container)):
    return await signal_svc.request_option_signal(c, p.user.id, body.asset_id, body.expiry_sec, body.market)


class Decision(BaseModel):
    account: Literal["demo", "real", "mock"] | None = None    # None = manual execution on the platform
    stake: Decimal | None = Field(default=None, gt=0, max_digits=12, decimal_places=2)


@router.post("/signals/{signal_id}/accept", tags=["signals"])
async def accept_signal(signal_id: str, body: Decision, p: Principal = Depends(rate_limited("decide", "30/minute")),
                        c=Depends(container)):
    return await signal_svc.decide(c, p.user.id, signal_id, "accept", stake=body.stake, account=body.account)


@router.post("/signals/{signal_id}/reject", tags=["signals"])
async def reject_signal(signal_id: str, p: Principal = Depends(member), c=Depends(container)):
    return await signal_svc.decide(c, p.user.id, signal_id, "reject")


@router.get("/signals/history", tags=["signals"])
async def signals_history(p: Principal = Depends(member), limit: int = Query(50, ge=1, le=200)):
    return {"items": await signal_svc.history(p.user.id, limit)}


@router.get("/signals/item/{signal_id}", tags=["signals"])
async def signal_item(signal_id: str, p: Principal = Depends(member), c=Depends(container)):
    """An issued signal; after its close time it carries the result graded on the broker's candles."""
    return {"signal": await signal_svc.evaluate(c, p.user.id, signal_id)}


@router.get("/signals/orders/{order_id}", tags=["signals"])
async def signal_order(order_id: int, p: Principal = Depends(member)):
    """Status of an accepted signal's order (the executor sends it within about a second)."""
    from ...models import Trade
    async with session_scope() as s:
        o = await s.get(TradeOrder, order_id)
        if o is None or o.user_id != p.user.id:
            raise ApiError("not_found", "Заявка не найдена", 404)
        t = (await s.execute(select(Trade).where(Trade.order_id == o.id))).scalar()
    error = o.error.split(":", 1)[-1] if o.error else None
    return {"id": o.id, "status": o.status, "error": error, "symbol": o.symbol, "direction": o.direction,
            "stake": str(o.stake), "trade": None if t is None else {
                "result": t.result, "pnl": str(t.pnl), "open_price": str(t.open_price),
                "expires_at": t.expires_at.isoformat(), "payout": t.payout}}


# ------------------------------------------------------------------ AUTO TRADE (options)
class SessionBody(BaseModel):
    account: Literal["demo", "real", "mock"]
    stake: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    expiry_sec: int
    max_trades: int = Field(ge=1, le=500)
    max_session_loss: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    budget: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    duration_min: int = Field(ge=1, le=24 * 60)
    assets: list[int] = Field(default_factory=list, max_length=30)
    scanner: bool = True
    real_confirmed: bool = False

    @field_validator("assets")
    @classmethod
    def unique(cls, v):
        return list(dict.fromkeys(v))

    def form(self) -> session_svc.SessionForm:
        return session_svc.SessionForm(account=self.account, stake=self.stake, expiry_sec=self.expiry_sec,
                                       max_trades=self.max_trades, max_session_loss=self.max_session_loss,
                                       budget=self.budget, duration_sec=self.duration_min * 60, assets=self.assets,
                                       scanner=self.scanner)


@router.get("/trading/settings", tags=["trading"])
async def trading_settings(p: Principal = Depends(member), c=Depends(container)):
    eff = await c.runtime.effective()
    async with session_scope() as s:
        ts = await s.get(TradingSettings, p.user.id)
    default_account = "mock" if c.settings.mock_mode else "demo"
    if ts is None:
        return {"account": default_account, "stake": str(eff.min_stake), "expiry_sec": eff.default_expiry,
                "max_trades": 10, "max_session_loss": str(min(eff.max_session_loss, Decimal("10"))),
                "budget": str(min(eff.max_session_loss, Decimal("20"))), "duration_min": 30, "assets": [], "scanner": True}
    return {"account": ts.account if ts.account in c.adapters else default_account, "stake": str(ts.stake),
            "expiry_sec": ts.expiry_sec, "max_trades": ts.max_trades, "max_session_loss": str(ts.max_session_loss),
            "budget": str(ts.budget), "duration_min": ts.duration_sec // 60, "assets": ts.assets, "scanner": ts.scanner}


@router.post("/trading/sessions/preview", tags=["trading"])
async def preview_session(body: SessionBody, p: Principal = Depends(rate_limited("preview", "30/minute")),
                          c=Depends(container)):
    return await session_svc.preview(c, p.user.id, body.form())


@router.post("/trading/sessions", tags=["trading"])
async def start_session(body: SessionBody, p: Principal = Depends(rate_limited("start", "10/minute")),
                        c=Depends(container), idempotency_key: str = Header(default="", alias="Idempotency-Key")):
    key = idempotency_key or uuid.uuid4().hex
    return await idempotent(p.user.id, "session_start", key, body.model_dump(mode="json"),
                            lambda: session_svc.start(c, p.user.id, body.form(), key, body.real_confirmed))


@router.get("/sessions/active", tags=["sessions"])
async def active_session(p: Principal = Depends(member)):
    async with session_scope() as s:
        sess = (await s.execute(select(TradeSession).where(TradeSession.user_id == p.user.id,
                                                           TradeSession.status.in_(ACTIVE))
                                .order_by(TradeSession.id.desc()).limit(1))).scalar()
    return {"session": session_svc.session_view(sess) if sess else None}


@router.get("/sessions/{session_id}", tags=["sessions"])
async def get_session(session_id: int, p: Principal = Depends(member)):
    from ...services.stats import trades as trades_of
    async with session_scope() as s:
        sess = await s.get(TradeSession, session_id)
    if sess is None or sess.user_id != p.user.id:
        raise ApiError("not_found", "Сессия не найдена", 404)
    all_trades = await trades_of(p.user.id, sess.account, 200, 0)
    return {"session": session_svc.session_view(sess), "trades": [t for t in all_trades if t["session_id"] == session_id]}


@router.post("/sessions/{session_id}/stop", tags=["sessions"])
async def stop_session(session_id: int, p: Principal = Depends(member)):
    return await session_svc.stop(p.user.id, session_id)


# ------------------------------------------------------------------ FUTURES / FOREX (interface only for now)
# Shown to users as "coming in the next update". No data or execution is simulated until the broker API
# documentation for these markets is integrated (see docs/AUDIT.md, section 10).
COMING_SOON = {
    "futures": {"title": "Futures — скоро", "message": "Торговля фьючерсами появится в ближайшем обновлении BinoTrade.",
                "planned": ["Сигналы с Entry, Stop Loss и Take Profit", "Настройка размера позиции и плеча",
                            "Автоматическая торговля с риск-менеджментом", "История и статистика позиций"]},
    "forex": {"title": "Forex — скоро", "message": "Раздел Forex появится в ближайшем обновлении BinoTrade.",
              "planned": ["Основные и кросс-валютные пары", "Сигналы с Entry, Stop Loss и Take Profit",
                          "Автоматическая торговля с риск-менеджментом", "История и статистика сделок"]},
}


@router.get("/futures/status", tags=["futures"])
async def futures_status(p: Principal = Depends(member)):
    return {"market": "futures", "available": False, "coming_soon": True, **COMING_SOON["futures"]}


@router.get("/forex/status", tags=["forex"])
async def forex_status(p: Principal = Depends(member)):
    return {"market": "forex", "available": False, "coming_soon": True, **COMING_SOON["forex"]}


@router.get("/options/status", tags=["options"])
async def options_status(p: Principal = Depends(member), c=Depends(container)):
    eff = await c.runtime.effective()
    return {"market": "options", "available": c.market is not None, "signals": eff.signal_mode_enabled,
            "execution": bool(c.adapters) and eff.auto_trading_enabled, "accounts": sorted(c.adapters),
            "mode": c.mode}
