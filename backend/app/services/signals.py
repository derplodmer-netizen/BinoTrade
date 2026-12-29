"""Signal Mode (OPTIONS): on-demand analysis that issues a signal — direction, entry window and close time.

The product flow is "signal only": the user gets the direction, enters by hand on Binodex before `enter_by`
(the decision window) and the position closes at `close_at` = created_at + expiry. After the close the signal is
graded on the same broker's 5-second candles (WIN / LOSS / DRAW) — see `evaluate`. Tokens are charged when a
signal is issued (key spend:signal:<id>); "no signal" is free. The accept/execute path below is kept for API
compatibility but the mini app no longer uses it.

Flow:
  request  -> scanner analyses real candles; no conditions met -> "no signal" with reasons (free);
              a signal -> stored ACTIVE with expires_at = now + SIGNAL_DECISION_WINDOW, bound to the quote time
  accept   -> only while ACTIVE and not expired; SIGNAL_TOKEN_COST charged once (key spend:signal:<id>);
              with a linked broker account: a `pending` order is queued and the executor sends it within ~1 s
              (it re-checks the window and RiskManager); otherwise the user gets a Binodex trade link to execute
              manually on the platform
  reject   -> REJECTED;  timeout -> EXPIRED (worker sweep)
Signals never open trades by themselves.
"""
from __future__ import annotations

import logging
import uuid
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import select, update

from ..core.db import session_scope
from ..models import MarketQuote, Signal, SignalHistory, TradeOrder, utcnow
from ..tokens.service import InsufficientTokens
from ..trading.scanner import AssetScanner, filter_assets
from ..trading.signal_engine import grade
from .users import add_activity

log = logging.getLogger("signals")
REQUEST_COOLDOWN_SEC = 5


class SignalError(Exception):
    def __init__(self, code: str, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


def _aware(dt, ref):
    return dt if dt.tzinfo else dt.replace(tzinfo=ref.tzinfo)


def close_at(s: Signal, ref):
    return _aware(s.created_at, ref) + timedelta(seconds=s.expiry_sec or 0)


def signal_view(s: Signal, now=None) -> dict:
    now = now or utcnow()
    exp = _aware(s.expires_at, now)
    a = s.analysis or {}
    return {"enter_by": exp.isoformat(), "close_at": close_at(s, now).isoformat(), "result": a.get("result"),
            "close_price": a.get("close_price"), "link": a.get("link"), "id": s.id, "market": s.market, "asset_id": s.asset_id, "symbol": s.symbol, "is_otc": s.is_otc,
            "direction": s.direction, "price": str(s.price), "timeframe": s.timeframe, "expiry_sec": s.expiry_sec,
            "payout": s.payout, "risk": s.risk, "basis": s.basis, "summary": (s.analysis or {}).get("summary"),
            "analysis": (s.analysis or {}).get("indicators"), "status": s.status,
            "created_at": s.created_at.isoformat(), "expires_at": exp.isoformat(),
            "seconds_left": max(0, int((exp - now).total_seconds())), "quote_ts": s.quote_ts.isoformat(),
            "tokens_charged": s.tokens_charged, "strategy": (s.analysis or {}).get("strategy")}


async def request_option_signal(c, user_id: int, asset_id: int | None, expiry_sec: int,
                                market: str | None = None) -> dict:
    eff = await c.runtime.effective()
    if not eff.signal_mode_enabled or eff.global_kill_switch:
        raise SignalError("feature_disabled", "Signal Mode отключён администратором", 403)
    if expiry_sec not in eff.allowed_expiries:
        raise SignalError("bad_expiry", "Эта экспирация недоступна")
    if c.market is None:
        raise SignalError("no_market", "Источник котировок не настроен", 503)
    now = utcnow()
    async with session_scope() as s:
        last = (await s.execute(select(Signal).where(Signal.user_id == user_id, Signal.market == "options")
                                .order_by(Signal.created_at.desc()).limit(1))).scalar()
        if last is not None:
            if last.status == "ACTIVE" and last.expires_at > now:
                return {"signal": signal_view(last, now), "reasons": {}}
            if (now - last.created_at).total_seconds() < REQUEST_COOLDOWN_SEC:
                raise SignalError("too_frequent", "Подожди несколько секунд перед новым анализом", 429)

    from ..brokers.base import BrokerError
    try:
        assets = await c.market.assets(None, expiry_sec, eff.min_asset_payout)
    except BrokerError as exc:
        raise SignalError("broker_unavailable", f"Каталог инструментов недоступен: {exc}", 503) from exc
    cands = filter_assets(assets, min_payout=eff.min_asset_payout, expiry_sec=expiry_sec,
                          disabled=eff.disabled_assets, only=[asset_id] if asset_id else None, signals=True)
    if market == "otc":            # the scanner stays inside the market the user opened on the home screen
        cands = [a for a in cands if a.is_otc]
    elif market == "official":
        cands = [a for a in cands if not a.is_otc]
    if not cands:
        raise SignalError("no_assets", f"Нет доступных инструментов с выплатой от {eff.min_asset_payout}%", 409)
    best, reasons, errors = await AssetScanner().best(c.market, cands, expiry_sec, int(now.timestamp() * 1000))
    if best is None:
        return {"signal": None, "reasons": reasons}
    signal_id = str(uuid.uuid4())
    cost = eff.signal_token_cost
    try:
        await c.tokens.spend(user_id, cost, "signal", signal_id)
    except InsufficientTokens as exc:
        raise SignalError("no_tokens", f"Нужно {cost} ток. на сигнал, на балансе {exc.balance}", 402) from exc

    sig, a = best.signal, best.asset
    from datetime import datetime, timezone
    quote_ts = datetime.fromtimestamp(sig.quote_ts_ms / 1000, timezone.utc)
    link = platform_trade_link(c, a.symbol, a.is_otc, expiry_sec)
    row = Signal(id=signal_id, market="options", tokens_charged=cost, user_id=user_id, broker=c.market.name, asset_id=a.asset_id,
                 symbol=a.symbol, is_otc=a.is_otc, direction=sig.direction, timeframe=sig.timeframe,
                 expiry_sec=expiry_sec, price=Decimal(str(sig.price)), payout=a.payout, risk=sig.risk,
                 analysis={"summary": sig.summary, "indicators": sig.indicators, "strength": sig.strength,
                           "strategy": sig.strategy, "link": link},
                 basis=sig.basis, status="ACTIVE", quote_ts=quote_ts, created_at=now,
                 expires_at=now + timedelta(seconds=eff.signal_decision_window))
    async with session_scope() as s:
        s.add(row)
        s.add(MarketQuote(broker=c.market.name, asset_id=a.asset_id, price=Decimal(str(sig.price)), ts=quote_ts,
                          source=f"{c.market.name}-5s"))
        await s.flush()
        s.add(SignalHistory(signal_id=row.id, status="ACTIVE"))
    await add_activity("signal", f"Сформирован сигнал {a.symbol} {sig.direction.upper()}", user_id=user_id,
                       is_demo=c.settings.mock_mode)
    return {"signal": signal_view(row, now), "reasons": {}}


async def decide(c, user_id: int, signal_id: str, action: str, *, stake: Decimal | None = None,
                 account: str | None = None) -> dict:
    eff = await c.runtime.effective()
    now = utcnow()
    async with session_scope() as s:
        sig = await s.get(Signal, signal_id, with_for_update=True)
        if sig is None or sig.user_id != user_id:
            raise SignalError("not_found", "Сигнал не найден", 404)
        if sig.status != "ACTIVE":
            raise SignalError("bad_state", "Решение по сигналу уже принято", 409)
        if now > sig.expires_at:
            sig.status = "EXPIRED"
            s.add(SignalHistory(signal_id=sig.id, status="EXPIRED"))
            raise SignalError("expired", "Время на решение истекло — сигнал больше не действует", 410)
        if action == "reject":
            sig.status, sig.decided_at = "REJECTED", now
            s.add(SignalHistory(signal_id=sig.id, status="REJECTED"))
            return {"signal": signal_view(sig, now)}
        sig_broker = sig.broker

    adapter = c.adapters.get(account) if account else None
    if account and adapter is None:
        raise SignalError("account_unavailable", "Этот счёт сейчас недоступен", 409)
    if adapter is not None:
        same_family = adapter.name.startswith("bdx_") and sig_broker.startswith("bdx_")
        if adapter.name != sig_broker and not same_family:
            raise SignalError("broker_mismatch", "Сигнал построен по котировкам другого брокера", 409)
        if stake is None:
            raise SignalError("bad_stake", "Укажи сумму сделки")

    # accept: charge first (idempotent by signal id), then queue
    cost = eff.signal_token_cost
    try:
        await c.tokens.spend(user_id, cost, "signal", signal_id)
    except InsufficientTokens as exc:
        raise SignalError("no_tokens", f"Нужно {cost} ток. для принятия сигнала, на балансе {exc.balance}", 402) from exc

    order_id = None
    async with session_scope() as s:
        sig = await s.get(Signal, signal_id, with_for_update=True)
        if sig.status != "ACTIVE" or now > sig.expires_at:
            await c.tokens.refund(user_id, cost, "signal", signal_id, "signal no longer active")
            raise SignalError("expired", "Время на решение истекло", 410)
        sig.status, sig.decided_at, sig.tokens_charged = "ACCEPTED", now, cost
        s.add(SignalHistory(signal_id=sig.id, status="ACCEPTED", note=f"account={account or 'manual'}"))
        if adapter is not None:
            o = TradeOrder(client_order_id=str(uuid.uuid4()), user_id=user_id, signal_id=sig.id, account=adapter.account,
                           broker_mode=adapter.name, asset_id=sig.asset_id, symbol=sig.symbol, is_otc=sig.is_otc,
                           direction=sig.direction, stake=stake, expiry_sec=sig.expiry_sec, status="pending")
            s.add(o)
            await s.flush()
            order_id = o.id
        view = signal_view(sig, now)
    manual = await trade_link(c, view, stake, account)
    await add_activity("signal_accept", f"{{who}} принял сигнал {view['symbol']}", user_id=user_id,
                       is_demo=c.settings.mock_mode)
    return {"signal": view, "order_id": order_id, "manual_link": manual}


def platform_trade_link(c, symbol: str, is_otc: bool, expiry_sec: int) -> str | None:
    """The pair opened on the Binodex platform itself (not the referral page): signed-in users land in the app
    with the pair and expiry set and confirm the trade there."""
    if c.settings.mock_mode:
        return None
    from ..brokers.binodex.partner_api import trade_link as build
    base = (c.settings.binodex_platform_url or "https://binodex.app").rstrip("/") + "/"
    return build(base, symbol=symbol, is_otc=is_otc, expiry_sec=expiry_sec, account=None)


async def trade_link(c, view: dict, stake: Decimal | None, account: str | None) -> str | None:
    """Binodex trade link (Partner API doc) on top of the partner's referral link; None without Partner API."""
    if c.partner is None or c.settings.mock_mode:
        return None
    from ..brokers.binodex.partner_api import trade_link as build
    try:
        base = await c.partner.ref_link("global")
    except Exception as exc:
        log.info("ref link unavailable: %s", type(exc).__name__)
        return None
    if not base:
        return None
    return build(base, symbol=view["symbol"], is_otc=view["is_otc"], expiry_sec=view["expiry_sec"],
                 amount=float(stake) if stake else None, account="real" if account == "real" else "demo")


async def expire_old() -> int:
    now = utcnow()
    async with session_scope() as s:
        res = await s.execute(update(Signal).where(Signal.status == "ACTIVE", Signal.expires_at < now)
                              .values(status="EXPIRED"))
        return res.rowcount or 0


async def evaluate(c, user_id: int, signal_id: str) -> dict:
    """Grade an issued signal after its close time on the broker's 5s candles: the close of the last candle that
    ends by `close_at` against the signal price. Until the candles cover the close time the result stays None."""
    now = utcnow()
    async with session_scope() as s:
        sig = await s.get(Signal, signal_id)
        if sig is None or sig.user_id != user_id:
            raise SignalError("not_found", "Сигнал не найден", 404)
        if sig.market in ("futures", "forex"):
            from . import levels as levels_svc
            return await levels_svc.evaluate(c, user_id, signal_id)
        view = signal_view(sig, now)
        closes = close_at(sig, now)
        if view["result"] or now < closes + timedelta(seconds=3) or c.market is None or not sig.expiry_sec:
            return view
        asset_id, direction, entry = sig.asset_id, sig.direction, float(sig.price)
    from ..brokers.base import BrokerError
    try:
        candles = await c.market.candles(asset_id, "5s", 120)
    except BrokerError as exc:
        log.info("signal grading: candles unavailable: %s", exc)
        return view
    graded = grade(direction, entry, candles, int(closes.timestamp() * 1000))
    if graded is None:
        return view
    result, close_price = graded
    async with session_scope() as s:
        sig = await s.get(Signal, signal_id, with_for_update=True)
        a = dict(sig.analysis or {})
        if not a.get("result"):
            a.update(result=result, close_price=close_price)
            sig.analysis = a
            s.add(SignalHistory(signal_id=sig.id, status=result, note=f"close={close_price}"))
        return signal_view(sig, utcnow())


async def history(user_id: int, limit: int = 50) -> list[dict]:
    async with session_scope() as s:
        rows = (await s.execute(select(Signal).where(Signal.user_id == user_id).order_by(Signal.created_at.desc())
                                .limit(limit))).scalars().all()
    now = utcnow()
    return [signal_view(r, now) for r in rows]
