"""FUTURES and FOREX signals: direction + entry, stop-loss, take-profit; the trade lives until one of them is hit
(see trading/levels.py).

Quotes: futures from Bybit linear with fallbacks (brokers/bybit.py; Binodex does not stream futures prices and
points to Bybit as its own price source), forex from Binodex GET /broker/chart for the forex instrument's asset_id. Pair lists come from Binodex
(GET /broker/pairs/futures, /broker/pairs/forex). The user opens the position on Binodex himself; trading
through the API needs the Binodex trading grant and the WebSocket, which this signal flow does not use.
"""
from __future__ import annotations

import asyncio
import logging
import time
import uuid
from datetime import timedelta
from decimal import Decimal

from ..core.db import session_scope
from ..models import Signal, SignalHistory, utcnow
from ..tokens.service import InsufficientTokens
from ..trading.levels import MAX_HOLD_SEC, PROFILES, LevelsSignal, analyze_levels, grade_levels
from ..trading.signal_engine import NoSignal
from .signals import SignalError, signal_view

log = logging.getLogger("levels")
MARKETS = ("futures", "forex")
FUTURES_MAJORS = ["BTC", "ETH", "SOL", "XRP", "BNB", "DOGE", "TON", "ADA", "AVAX", "LINK", "LTC", "TRX"]
FOREX_MAJORS = ["EUR/USD", "GBP/USD", "USD/JPY", "AUD/USD", "USD/CAD", "USD/CHF", "NZD/USD", "EUR/JPY",
                "GBP/JPY", "EUR/GBP"]
SCAN_DEPTH = 8
BAR_SEC = {"1m": 60, "5m": 300, "15m": 900, "1h": 3600}
_pairs_cache: dict[str, tuple[float, list[dict]]] = {}
_candle_cache: dict[tuple, tuple[float, list]] = {}
CANDLE_TTL = 20


def _bybit(c):
    if getattr(c, "bybit", None) is None:
        from ..brokers.bybit import BybitFeed
        c.bybit = BybitFeed()
    return c.bybit


async def pairs(c, market: str) -> list[dict]:
    if market not in MARKETS:
        raise SignalError("bad_market", "Неизвестный рынок")
    hit = _pairs_cache.get(market)
    if hit and time.monotonic() - hit[0] < 120:
        return hit[1]
    if c.binodex_client is None:
        raise SignalError("no_market", "Источник котировок не настроен", 503)
    if market == "futures":
        rows = await c.binodex_client.get_futures_pairs()
        out = [{"asset_id": int(r["id"]), "symbol": str(r["symbol"]), "type": r.get("type"), "open": True,
                "max_leverage": r.get("max_leverage"), "digits": r.get("digits"), "tick_size": r.get("tick_size")}
               for r in rows]
        rank = {s: i for i, s in enumerate(FUTURES_MAJORS)}
    else:
        rows = await c.binodex_client.get_forex_pairs()
        out = [{"asset_id": int(r["id"]), "symbol": str(r["symbol"]), "type": r.get("type", "currency"),
                "open": bool(r.get("is_open", True)) and r.get("trade_mode", "full") == "full",
                "max_leverage": r.get("max_leverage"), "digits": r.get("digits"), "spec": forex_spec(r)}
               for r in rows if r.get("trade_mode", "full") != "disabled"]
        rank = {s: i for i, s in enumerate(FOREX_MAJORS)}
    out.sort(key=lambda p: (not p["open"], rank.get(p["symbol"], 999), p["symbol"]))
    _pairs_cache[market] = (time.monotonic(), out)
    return out


def forex_spec(r: dict) -> dict:
    """Instrument terms the platform's order ticket uses (Binodex GET /broker/pairs/forex)."""
    keys = ("base", "quote", "digits", "pip_size", "contract_size", "min_volume", "max_volume", "volume_step",
            "max_leverage", "swap_long", "swap_short", "commission_per_lot", "quote_to_usd", "stops_level")
    return {k: r.get(k) for k in keys}


async def quote_usd_rate(c, pair: dict) -> float | None:
    """One unit of the pair's quote currency in USD: 1 for …/USD, else via the converter pair the instrument names
    (quote_to_usd: {asset_id, op}) at its last chart price. None when it cannot be determined."""
    spec = pair.get("spec") or {}
    if (spec.get("quote") or str(pair["symbol"]).split("/")[-1]).upper() == "USD":
        return 1.0
    conv = spec.get("quote_to_usd")
    if not isinstance(conv, dict) or "asset_id" not in conv:
        return None
    try:
        ks = await candles(c, "forex", {"asset_id": int(conv["asset_id"]), "symbol": "conv"}, "1m", 5)
    except Exception:
        return None
    if not ks:
        return None
    mid = float(ks[-1].c)
    return mid if conv.get("op") == "mul" else (1 / mid if mid else None)


async def candles(c, market: str, pair: dict, tf: str, limit: int = 200) -> list:
    """Closed candles only, oldest first. Cached for CANDLE_TTL seconds (the scan and the chart ask for the same)."""
    key = (market, pair["asset_id"], pair["symbol"], tf, limit)
    hit = _candle_cache.get(key)
    if hit and time.monotonic() - hit[0] < CANDLE_TTL:
        return hit[1]
    bar_ms = BAR_SEC[tf] * 1000
    now_ms = int(time.time() * 1000)
    if market == "futures":
        rows = await _bybit(c).candles(pair["symbol"], tf, limit)
    else:
        rows = await c.binodex_client.get_chart(pair["asset_id"], tf, now_ms - (limit + 2) * bar_ms, limit + 2)
    out = [k for k in rows if k.t + bar_ms <= now_ms]
    if out:
        _candle_cache[key] = (time.monotonic(), out)
    if len(_candle_cache) > 500:
        _candle_cache.clear()
    return out


async def _analyze(c, market: str, pair: dict, profile: str) -> LevelsSignal | NoSignal:
    htf_tf, ltf_tf = PROFILES[profile]
    try:
        htf, ltf = await asyncio.gather(candles(c, market, pair, htf_tf), candles(c, market, pair, ltf_tf))
    except Exception as exc:
        log.info("levels %s %s: quotes unavailable: %s", market, pair["symbol"], type(exc).__name__)
        return NoSignal(pair["symbol"], ["Котировки недоступны"])
    max_age = 3 * BAR_SEC[ltf_tf] * 1000
    return analyze_levels(pair["symbol"], htf, ltf, int(time.time() * 1000), profile, max_age_ms=max_age, market=market)


def levels_view(s: Signal, now=None) -> dict:
    v = signal_view(s, now)
    a = s.analysis or {}
    v.update(entry=str(s.entry) if s.entry is not None else None,
             stop_loss=str(s.stop_loss) if s.stop_loss is not None else None,
             take_profit=str(s.take_profit) if s.take_profit is not None else None,
             horizon=a.get("horizon"), strength=a.get("strength"), exit_reason=a.get("exit_reason"),
             forex=a.get("forex"), futures=a.get("futures"), eta_min=a.get("eta_min"), profile=a.get("profile"))
    return v


async def request(c, user_id: int, market: str, asset_id: int | None, horizon: str | None = None) -> dict:
    """horizon is ignored (older clients send it): the engine picks the setup and the trade runs to TP or SL."""
    eff = await c.runtime.effective()
    if not eff.signal_mode_enabled or eff.global_kill_switch:
        raise SignalError("feature_disabled", "Сигналы отключены администратором", 403)
    all_pairs = await pairs(c, market)
    if asset_id is not None:
        pool = [p for p in all_pairs if p["asset_id"] == asset_id]
        if not pool:
            raise SignalError("bad_asset", "Пара недоступна", 409)
        if not pool[0]["open"]:
            raise SignalError("market_closed", "Рынок по этой паре сейчас закрыт", 409)
    else:
        pool = [p for p in all_pairs if p["open"]][:SCAN_DEPTH]
    if not pool:
        return {"signal": None, "reasons": {"—": ["Сейчас нет открытых пар"]}}
    jobs = [(p, prof) for p in pool for prof in PROFILES]
    results = await asyncio.gather(*(_analyze(c, market, p, prof) for p, prof in jobs))
    reasons: dict[str, list[str]] = {}
    best: tuple[dict, LevelsSignal] | None = None
    for (p, _), r in zip(jobs, results):
        if isinstance(r, NoSignal):
            reasons.setdefault(p["symbol"], r.reasons)
        elif best is None or r.strength > best[1].strength:
            best = (p, r)
    for p in pool:                      # a pair with a signal on one setup is not "no signal"
        if best and p is best[0]:
            reasons.pop(p["symbol"], None)
    if best is None:
        log.info("levels %s: no signal: %s", market, {k: v[0] for k, v in reasons.items()})
        return {"signal": None, "reasons": reasons}
    pair, sig = best

    signal_id = str(uuid.uuid4())
    cost = eff.signal_token_cost
    try:
        await c.tokens.spend(user_id, cost, "signal", signal_id)
    except InsufficientTokens as exc:
        raise SignalError("no_tokens", f"Нужно {cost} ток. на сигнал, на балансе {exc.balance}", 402) from exc
    now = utcnow()
    link = (c.settings.binodex_platform_url or "https://binodex.app").rstrip("/") + "/"
    extra = {}
    if market == "futures":
        extra["futures"] = {"max_leverage": pair.get("max_leverage"), "tick_size": pair.get("tick_size"),
                            "sl_pct": round(abs(sig.entry - sig.stop_loss) / sig.entry * 100, 4),
                            "tp_pct": round(abs(sig.take_profit - sig.entry) / sig.entry * 100, 4)}
    if market == "forex":
        spec = dict(pair.get("spec") or {})
        pip = float(spec.get("pip_size") or 0) or None
        extra["forex"] = {**spec, "usd_rate": await quote_usd_rate(c, pair),
                          "sl_pips": round(abs(sig.entry - sig.stop_loss) / pip, 1) if pip else None,
                          "tp_pips": round(abs(sig.take_profit - sig.entry) / pip, 1) if pip else None}
    row = Signal(id=signal_id, market=market, user_id=user_id, broker="binodex", asset_id=pair["asset_id"],
                 symbol=sig.symbol, is_otc=False, direction=sig.direction, timeframe=sig.timeframe,
                 expiry_sec=MAX_HOLD_SEC, price=Decimal(str(sig.entry)), entry=Decimal(str(sig.entry)),
                 stop_loss=Decimal(str(round(sig.stop_loss, 8))), take_profit=Decimal(str(round(sig.take_profit, 8))),
                 risk=sig.risk, basis=sig.basis, status="ACTIVE", tokens_charged=cost,
                 analysis={"indicators": sig.indicators, "summary": sig.summary, "strategy": "trend_levels_v1",
                           "profile": sig.profile, "eta_min": sig.eta_min, "strength": sig.strength, "link": link,
                           "bar_tf": PROFILES[sig.profile][1],
                           **extra},
                 quote_ts=now, created_at=now, expires_at=now + timedelta(seconds=eff.signal_decision_window))
    async with session_scope() as s:
        s.add(row)
        s.add(SignalHistory(signal_id=signal_id, status="ACTIVE", note=f"{market} {sig.direction}"))
        await s.flush()
        return {"signal": levels_view(row, now), "reasons": reasons}


async def evaluate(c, user_id: int, signal_id: str) -> dict:
    """Grade a futures / forex signal: first level touched, or the close after the safety cap."""
    now = utcnow()
    async with session_scope() as s:
        sig = await s.get(Signal, signal_id)
        if sig is None or sig.user_id != user_id:
            raise SignalError("not_found", "Сигнал не найден", 404)
        view = levels_view(sig, now)
        if view["result"] or sig.entry is None:
            return view
        market, asset_id, symbol = sig.market, sig.asset_id, sig.symbol
        a = sig.analysis or {}
        tf = a.get("bar_tf") or "1m"
        start = sig.created_at if sig.created_at.tzinfo else sig.created_at.replace(tzinfo=now.tzinfo)
        args = (sig.direction, float(sig.entry), float(sig.stop_loss), float(sig.take_profit))
        end_ms = int(start.timestamp() * 1000) + (sig.expiry_sec or 0) * 1000
    pair = {"asset_id": asset_id, "symbol": symbol}
    try:
        elapsed_bars = int((time.time() * 1000 - start.timestamp() * 1000) / (BAR_SEC[tf] * 1000)) + 3
        ks = await candles(c, market, pair, tf, max(30, min(1000, elapsed_bars)))
    except Exception as exc:
        log.info("levels grading %s: %s", signal_id, type(exc).__name__)
        return view
    graded = grade_levels(*args, ks, int(start.timestamp() * 1000), end_ms, BAR_SEC[tf] * 1000)
    if graded is None:
        return view
    result, exit_price = graded
    async with session_scope() as s:
        sig = await s.get(Signal, signal_id, with_for_update=True)
        a = dict(sig.analysis or {})
        if not a.get("result"):
            reason = "tp" if result == "WIN" and exit_price == float(sig.take_profit) else \
                     "sl" if result == "LOSS" and exit_price == float(sig.stop_loss) else "time"
            a.update(result=result, close_price=exit_price, exit_reason=reason)
            sig.analysis = a
            s.add(SignalHistory(signal_id=sig.id, status=result, note=f"exit={exit_price} {reason}"))
        return levels_view(sig, utcnow())
