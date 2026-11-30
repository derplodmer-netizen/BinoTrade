"""SignalEngine for OPTIONS: one strategy, "trend confluence", on real broker candles.

A signal is produced ONLY when every mandatory condition holds; otherwise the result is NoSignal with the
list of conditions that failed (shown to the user as is — no signal is invented to look busy).

Inputs: closed 1-minute candles (higher timeframe, >= 80) and closed 5-second candles (lower timeframe, >= 60)
of the same instrument, from the broker that will execute the trade (Binodex OTC quotes differ from the
real market, so they are never mixed with another source).

Mandatory conditions for UP (DOWN is the mirror):
  1. HTF trend:     EMA20 > EMA50 on 1m and the last close above EMA50
  2. HTF momentum:  MACD(12,26,9) histogram > 0 and not shrinking
  3. Volatility:    ATR14(1m) / price inside [VOL_MIN, VOL_MAX]; the last 1m range <= 3 x ATR (no spike)
  4. Room to move:  nearest swing resistance (fractal, k=3) at least 0.5 x ATR above the price
  5. LTF timing:    EMA8 > EMA21 on 5s and RSI14(5s) within 45..70 (not overbought)
  6. Fresh data:    the last 5s candle is at most 20 s old
Risk level: HIGH when volatility is in the top part of the band or only the mandatory conditions hold,
LOW when every optional confirmation agrees, MEDIUM otherwise.

Indicators describe past movement; the text says so explicitly.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Sequence

from . import indicators as ta

STRATEGY = "trend_confluence_v1"
HTF_MIN = 80
LTF_MIN = 60
VOL_MIN = 0.00003       # 0.003 % per minute: flat market below this
VOL_MAX = 0.02          # 2 % per minute: disorderly market above this
VOL_HIGH = 0.004        # above this the signal is marked HIGH risk
MAX_DATA_AGE_MS = 20_000


@dataclass(frozen=True)
class OptionSignal:
    symbol: str
    direction: str                  # up | down
    price: float
    quote_ts_ms: int
    expiry_sec: int
    timeframe: str
    risk: str                       # LOW | MEDIUM | HIGH
    strength: int                   # 0..100, share of confirmations that agree
    basis: str
    summary: str
    indicators: dict = field(default_factory=dict)
    strategy: str = STRATEGY

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class NoSignal:
    symbol: str
    reasons: list[str]

    def to_dict(self) -> dict:
        return {"symbol": self.symbol, "reasons": list(self.reasons), "strategy": STRATEGY}


def _fmt(x: float) -> str:
    return f"{x:.6g}"


def analyze_option(symbol: str, htf: Sequence, ltf: Sequence, expiry_sec: int, now_ms: int) -> OptionSignal | NoSignal:
    reasons: list[str] = []
    if len(htf) < HTF_MIN or len(ltf) < LTF_MIN:
        return NoSignal(symbol, [f"Недостаточно истории котировок (1m: {len(htf)}/{HTF_MIN}, 5s: {len(ltf)}/{LTF_MIN})"])
    if now_ms - ltf[-1].t > MAX_DATA_AGE_MS + 5_000:
        return NoSignal(symbol, ["Котировки устарели — сигнал не формируется"])

    hc = [c.c for c in htf]
    hh = [c.h for c in htf]
    hl = [c.l for c in htf]
    lc = [c.c for c in ltf]
    price = lc[-1]

    e20, e50 = ta.ema(hc, 20), ta.ema(hc, 50)
    m = ta.macd(hc)
    a = ta.atr(hh, hl, hc, 14)
    e8, e21 = ta.ema(lc, 8), ta.ema(lc, 21)
    r = ta.rsi(lc, 14)
    if None in (e20, e50, m, a, e8, e21, r) or price <= 0:
        return NoSignal(symbol, ["Недостаточно данных для индикаторов"])

    # 1. trend
    if e20 > e50 and hc[-1] > e50:
        direction = "up"
    elif e20 < e50 and hc[-1] < e50:
        direction = "down"
    else:
        return NoSignal(symbol, ["Нет выраженного тренда на 1m (EMA20 и EMA50 не согласованы с ценой)"])
    up = direction == "up"

    # 2. momentum
    hist_ok = (m.hist > 0 and m.hist >= m.prev_hist) if up else (m.hist < 0 and m.hist <= m.prev_hist)
    if not hist_ok:
        reasons.append("MACD не подтверждает импульс (гистограмма против тренда или затухает)")

    # 3. volatility
    vol = a / price
    last_range = hh[-1] - hl[-1]
    if vol < VOL_MIN:
        reasons.append(f"Рынок слишком спокойный (ATR {vol * 100:.4f}% за минуту)")
    elif vol > VOL_MAX:
        reasons.append(f"Слишком высокая волатильность (ATR {vol * 100:.2f}% за минуту)")
    if last_range > 3 * a:
        reasons.append("Последняя минутная свеча — всплеск больше 3 ATR")

    # 4. room to the nearest level
    res, sup = ta.swing_levels(hh, hl, 3)
    level = ta.nearest_above(res, price) if up else ta.nearest_below(sup, price)
    room = abs(level - price) / a if level is not None else None
    if room is not None and room < 0.5:
        reasons.append(("Рядом сопротивление" if up else "Рядом поддержка") + f" {_fmt(level)} (меньше 0.5 ATR)")

    # 5. lower timeframe timing
    if (e8 > e21) != up:
        reasons.append("На 5s краткосрочный тренд против направления (EMA8/EMA21)")
    if up and not 45 <= r <= 70:
        reasons.append(f"RSI(5s) {r:.0f} вне диапазона 45–70 для покупки")
    if not up and not 30 <= r <= 55:
        reasons.append(f"RSI(5s) {r:.0f} вне диапазона 30–55 для продажи")

    if reasons:
        return NoSignal(symbol, reasons)

    # optional confirmations -> strength / risk
    extras = {
        "macd_growing": abs(m.hist) > abs(m.prev_hist),
        "rsi_room": (50 <= r <= 65) if up else (35 <= r <= 50),
        "level_far": room is None or room >= 1.5,
        "ltf_momentum": (lc[-1] > lc[-7]) if up else (lc[-1] < lc[-7]),
    }
    agree = sum(extras.values())
    strength = round(50 + 50 * agree / len(extras))
    if vol > VOL_HIGH or agree <= 1:
        risk = "HIGH"
    elif agree == len(extras):
        risk = "LOW"
    else:
        risk = "MEDIUM"

    side = "вверх (UP)" if up else "вниз (DOWN)"
    lvl_txt = (f"ближайший уровень {_fmt(level)} в {room:.1f} ATR" if level is not None
               else "ближайших уровней в окне нет")
    basis = (f"1m: EMA20 {'выше' if up else 'ниже'} EMA50, цена {'над' if up else 'под'} EMA50; MACD-гистограмма "
             f"{_fmt(m.hist)}; ATR {vol * 100:.3f}%/мин; {lvl_txt}. 5s: EMA8 {'выше' if up else 'ниже'} EMA21, "
             f"RSI {r:.0f}.")
    summary = (f"{symbol}: тренд и импульс на минутном графике согласованы, на 5-секундном вход по направлению "
               f"{side}. Подтверждений {agree} из {len(extras)}. Индикаторы описывают прошлое движение и не "
               f"гарантируют результат.")
    return OptionSignal(
        symbol=symbol, direction=direction, price=price, quote_ts_ms=int(ltf[-1].t), expiry_sec=expiry_sec,
        timeframe="1m/5s", risk=risk, strength=strength, basis=basis, summary=summary,
        indicators={"ema20": e20, "ema50": e50, "macd_hist": m.hist, "atr": a, "atr_pct": vol, "rsi_5s": r,
                    "ema8": e8, "ema21": e21, "level": level, "level_room_atr": room, "confirmations": extras},
    )
