"""Signals with levels for FUTURES and FOREX: direction, entry, stop-loss and take-profit. No fixed horizon: the
trade lives until the price touches the take-profit or the stop-loss (with a 24-hour safety cap).

The engine looks at two setups and keeps the stronger one, so it decides the trade length itself:
    intraday — trend on 15m, entry on 5m (usually 30 min – 2 h);
    swing    — trend on 1h, entry on 15m (usually 2 – 5 h).

The direction and its strength come from the same weighted vote as the options engine (signal_engine). Levels are
set like a trader would (see narrative.py):
    stop-loss   — behind the nearest swing low / high when it is 0.6–2.5 ATR away, else SL_ATR x ATR;
    take-profit — the nearest unfilled imbalance or swing level in the direction of the trade when it gives at
                  least MIN_RR reward / risk and is within 4 ATR, else max(TP_ATR x ATR, 1.5 x risk).

Grading: whichever level the price touches first decides (WIN at take-profit, LOSS at stop-loss); a candle that
touches both counts as LOSS (the cautious reading). Untouched after 24 hours, the close then decides.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Sequence

from .narrative import explain, fmt, read_chart
from .signal_engine import NoSignal, OptionSignal, analyze_option

SL_ATR = 1.2
TP_ATR = 2.0
MIN_RR = 1.2
MAX_HOLD_SEC = 24 * 3600
TF_MIN = {"1m": 1, "5m": 5, "15m": 15, "1h": 60}
# profile -> (trend timeframe, entry timeframe)
PROFILES = {"intraday": ("15m", "5m"), "swing": ("1h", "15m")}


@dataclass
class LevelsSignal:
    symbol: str
    direction: str              # long | short
    entry: float
    stop_loss: float
    take_profit: float
    quote_ts_ms: int
    profile: str
    timeframe: str
    risk: str
    strength: int
    eta_min: int                # rough expected time to the take-profit
    basis: str
    summary: str
    indicators: dict = field(default_factory=dict)


def eta_minutes(dist: float, atr: float, tf: str) -> int:
    """A trend move covers about half an ATR per bar net: bars ~ 2 x distance / ATR. Clamped to 30 min – 5 h."""
    bars = 2 * dist / atr if atr > 0 else 4
    mins = bars * TF_MIN[tf]
    return int(min(300, max(30, round(mins / 15) * 15)))


def analyze_levels(symbol: str, htf: Sequence, ltf: Sequence, now_ms: int, profile: str, *,
                   max_age_ms: int, market: str) -> LevelsSignal | NoSignal:
    """htf / ltf: CLOSED candles, oldest first. market: futures | forex (only changes the wording)."""
    if profile not in PROFILES:
        return NoSignal(symbol, ["Неизвестный профиль сделки"])
    htf_label, ltf_label = PROFILES[profile]
    if not ltf:
        return NoSignal(symbol, ["Нет котировок"])
    if now_ms - ltf[-1].t > max_age_ms:
        return NoSignal(symbol, ["Котировки устарели — сигнал не формируется"])
    # the options engine checks freshness against its own 5-second feed: we checked it above for these timeframes
    res = analyze_option(symbol, htf, ltf, 3600, int(ltf[-1].t) + 1)
    if isinstance(res, NoSignal):
        return res
    assert isinstance(res, OptionSignal)
    ind = res.indicators
    atr = float(ind["atr"])
    entry = float(ltf[-1].c)
    long = res.direction == "up"
    sgn = 1 if long else -1
    r = read_chart(htf, atr)

    # stop: behind the structure when it is at a sane distance
    swing = r.swing_low if long else r.swing_high
    if swing is not None and 0.6 * atr <= abs(entry - swing) <= 2.5 * atr:
        sl = swing - sgn * 0.15 * atr
        stop_txt = f"{fmt(sl)}, за ближайшим {'минимумом' if long else 'максимумом'} {fmt(swing)}"
    else:
        sl = entry - sgn * SL_ATR * atr
        stop_txt = f"{fmt(sl)}, на расстоянии обычного колебания цены"
    risk_dist = abs(entry - sl)

    # target: the imbalance or level the price is heading to, if it pays enough and is reachable
    tp, target_txt = None, None
    gap = r.gap_above if long else r.gap_below
    opposite = r.swing_high if long else r.swing_low
    for lvl, why in ((gap.mid if gap else None, "середина имбаланса"),
                     ((opposite - sgn * 0.1 * atr) if opposite is not None else None,
                      "перед ближайшим " + ("максимумом" if long else "минимумом"))):
        if lvl is None:
            continue
        d = (lvl - entry) * sgn
        if d >= MIN_RR * risk_dist and d <= 4 * atr:
            tp, target_txt = lvl, f"{fmt(lvl)} ({why})"
            break
    if tp is None:
        tp = entry + sgn * max(TP_ATR * atr, 1.5 * risk_dist)
        target_txt = fmt(tp)

    side = ("LONG" if long else "SHORT") if market == "futures" else ("BUY" if long else "SELL")
    rr = abs(tp - entry) / risk_dist if risk_dist else 0
    eta = eta_minutes(abs(tp - entry), atr, htf_label)
    basis = explain(symbol, long, r, tf=htf_label, ema_with=ind["votes"]["ema_trend_1m"],
                    macd_with=ind["votes"]["macd_side"], macd_growing=ind["votes"]["macd_growing"],
                    rsi=float(ind["rsi"]), risks=ind["risks"], target=target_txt, stop=stop_txt)
    summary = (f"{side}, сила {res.strength}/100. Вход {fmt(entry)}, стоп {fmt(sl)}, тейк {fmt(tp)} "
               f"(риск к прибыли 1:{rr:.1f}). Сделка держится до тейка или стопа. "
               f"Анализ описывает прошлое движение и не гарантирует результат.")
    out = dict(ind)
    out.update(sl_atr=round(risk_dist / atr, 2) if atr else None, rr=round(rr, 2),
               structure=r.structure, gap=[gap.lo, gap.hi] if gap else None)
    return LevelsSignal(symbol=symbol, direction="long" if long else "short", entry=entry, stop_loss=sl,
                        take_profit=tp, quote_ts_ms=int(ltf[-1].t), profile=profile,
                        timeframe=f"{htf_label}/{ltf_label}", risk=res.risk, strength=res.strength, eta_min=eta,
                        basis=basis, summary=summary, indicators=out)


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
        return None                         # not over yet (or data has a gap): keep waiting
    close = float(done[-1].c)
    if close == entry:
        return "DRAW", close
    return ("WIN" if (close > entry) == long else "LOSS"), close
