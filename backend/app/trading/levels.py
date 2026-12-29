"""Signals with levels for FUTURES and FOREX: direction, entry, stop-loss and take-profit, and a horizon.

The direction and its strength come from the same weighted vote as the options engine (signal_engine), run on
closed candles of two timeframes (e.g. 5m trend + 1m entry for a 15-minute horizon). Levels are set from the ATR
of the trend timeframe:

    stop-loss   = entry -/+ SL_ATR x ATR
    take-profit = entry +/- TP_ATR x ATR        (reward / risk = TP_ATR / SL_ATR)

A signal is graded on the candles after it was issued: whichever level the price touches first decides
(WIN at take-profit, LOSS at stop-loss); a candle that touches both counts as LOSS (we cannot know the order
inside a candle, so the cautious reading). If neither is touched by the end of the horizon, the close at the
horizon against the entry decides. Indicators describe past movement; the text says so.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Sequence

from .signal_engine import NoSignal, OptionSignal, analyze_option

SL_ATR = 1.2
TP_ATR = 2.0

# horizon -> (trend timeframe, entry timeframe, horizon seconds, bar seconds of the entry timeframe)
HORIZONS = {
    "15m": ("5m", "1m", 900, 60),
    "1h": ("15m", "5m", 3600, 300),
}


@dataclass
class LevelsSignal:
    symbol: str
    direction: str              # long | short
    entry: float
    stop_loss: float
    take_profit: float
    quote_ts_ms: int
    horizon: str
    timeframe: str
    risk: str
    strength: int
    basis: str
    summary: str
    indicators: dict = field(default_factory=dict)


def _fmt(v: float) -> str:
    return f"{v:.6g}" if abs(v) < 1000 else f"{v:,.2f}".replace(",", " ")


def analyze_levels(symbol: str, htf: Sequence, ltf: Sequence, now_ms: int, horizon: str, *,
                   max_age_ms: int, market: str) -> LevelsSignal | NoSignal:
    """htf / ltf: CLOSED candles, oldest first. market: futures | forex (only changes the wording)."""
    if horizon not in HORIZONS:
        return NoSignal(symbol, ["Неизвестный горизонт"])
    htf_label, ltf_label, horizon_sec, _ = HORIZONS[horizon]
    if not ltf:
        return NoSignal(symbol, ["Нет котировок"])
    if now_ms - ltf[-1].t > max_age_ms:
        return NoSignal(symbol, ["Котировки устарели — сигнал не формируется"])
    # the options engine checks freshness against its own 5-second feed: we checked it above for these timeframes
    res = analyze_option(symbol, htf, ltf, horizon_sec, int(ltf[-1].t) + 1)
    if isinstance(res, NoSignal):
        return res
    assert isinstance(res, OptionSignal)
    atr = float(res.indicators["atr"])
    entry = float(ltf[-1].c)
    long = res.direction == "up"
    sl = entry - SL_ATR * atr if long else entry + SL_ATR * atr
    tp = entry + TP_ATR * atr if long else entry - TP_ATR * atr
    side = ("LONG" if long else "SHORT") if market == "futures" else ("BUY" if long else "SELL")
    basis = res.basis.replace("1m:", f"{htf_label}:", 1).replace("5s:", f"{ltf_label}:")
    summary = (f"{symbol}: {side}, сила {res.strength}/100. Вход {_fmt(entry)}, стоп {_fmt(sl)}, тейк {_fmt(tp)} "
               f"(риск к прибыли 1:{TP_ATR / SL_ATR:.1f}). Индикаторы описывают прошлое движение и не гарантируют результат.")
    ind = dict(res.indicators)
    ind.update(sl_atr=SL_ATR, tp_atr=TP_ATR)
    return LevelsSignal(symbol=symbol, direction="long" if long else "short", entry=entry, stop_loss=sl,
                        take_profit=tp, quote_ts_ms=int(ltf[-1].t), horizon=horizon,
                        timeframe=f"{htf_label}/{ltf_label}", risk=res.risk, strength=res.strength,
                        basis=basis, summary=summary, indicators=ind)


def grade_levels(direction: str, entry: float, sl: float, tp: float, candles: Sequence, start_ms: int,
                 end_ms: int, bar_ms: int) -> tuple[str, float] | None:
    """WIN / LOSS / DRAW and the exit price, or None while it cannot be decided yet.
    candles: oldest first, any that started at or after start_ms count; the last one must be closed by end_ms
    for a time exit."""
    long = direction == "long"
    after = [k for k in candles if k.t + bar_ms > start_ms]
    for k in after:
        if k.t >= end_ms:
            break
        hit_sl = k.l <= sl if long else k.h >= sl
        hit_tp = k.h >= tp if long else k.l <= tp
        if hit_sl:
            return "LOSS", sl
        if hit_tp:
            return "WIN", tp
    done = [k for k in after if k.t + bar_ms <= end_ms]
    if not done or done[-1].t + bar_ms < end_ms:
        return None                         # the horizon is not over (or data has a gap): keep waiting
    close = float(done[-1].c)
    if close == entry:
        return "DRAW", close
    return ("WIN" if (close > entry) == long else "LOSS"), close
