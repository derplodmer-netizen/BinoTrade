"""Price-action read of a chart, written the way a trader explains a setup.

What it looks at (closed candles, oldest first):
  * market structure from fractal swing points: higher highs + higher lows = ascending, lower highs + lower lows =
    descending, otherwise a range; a close beyond the last swing is a break of structure;
  * imbalances (fair value gaps): three candles where the first and third do not overlap, leaving a price zone
    traded in one direction only. A zone the price has not come back to yet is "unfilled"; price often returns to
    such zones, so an unfilled gap in the direction of the trade is a natural target;
  * the nearest swing high / low as resistance / support (stops go behind them).

The text describes past movement and what the setup expects; it never promises the result.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence


@dataclass(frozen=True)
class Gap:
    lo: float
    hi: float
    bullish: bool       # left by a move up (zone below later prices) or down

    @property
    def mid(self) -> float:
        return (self.lo + self.hi) / 2


@dataclass(frozen=True)
class Read:
    structure: str                  # up | down | range
    broke: str | None               # up | down: last close is beyond the last swing high / low
    swing_high: float | None
    swing_low: float | None
    gap_below: Gap | None           # nearest unfilled imbalance under the price
    gap_above: Gap | None           # nearest unfilled imbalance over the price


def _swings(highs: Sequence[float], lows: Sequence[float], k: int) -> tuple[list[float], list[float]]:
    hs, ls = [], []
    for i in range(k, len(highs) - k):
        if all(highs[i] >= highs[j] for j in range(i - k, i + k + 1) if j != i):
            hs.append(highs[i])
        if all(lows[i] <= lows[j] for j in range(i - k, i + k + 1) if j != i):
            ls.append(lows[i])
    return hs, ls


def _gaps(candles: Sequence, min_size: float, lookback: int = 80) -> list[Gap]:
    """Unfilled imbalances in the last `lookback` candles, newest first."""
    ks = list(candles)[-lookback:]
    out: list[Gap] = []
    for i in range(len(ks) - 1, 1, -1):
        a, c = ks[i - 2], ks[i]
        later = ks[i + 1:]
        if c.l > a.h and c.l - a.h >= min_size:              # gap left by a move up
            lo, hi = a.h, c.l
            low_after = min((k.l for k in later), default=hi)
            if low_after > lo:                               # not fully filled yet
                out.append(Gap(lo, min(hi, low_after), True))
        elif a.l > c.h and a.l - c.h >= min_size:            # gap left by a move down
            lo, hi = c.h, a.l
            high_after = max((k.h for k in later), default=lo)
            if high_after < hi:
                out.append(Gap(max(lo, high_after), hi, False))
    return out


def read_chart(candles: Sequence, atr: float, k: int = 2) -> Read:
    highs = [x.h for x in candles]
    lows = [x.l for x in candles]
    price = candles[-1].c
    hs, ls = _swings(highs[:-1], lows[:-1], k)
    structure = "range"
    if len(hs) >= 2 and len(ls) >= 2:
        if hs[-1] > hs[-2] and ls[-1] > ls[-2]:
            structure = "up"
        elif hs[-1] < hs[-2] and ls[-1] < ls[-2]:
            structure = "down"
    if structure == "range" and len(candles) >= 30:
        # a steady trend may print no clean swings: judge it by how far it went against its usual bar size
        move = price - candles[-30].c
        if abs(move) > 3 * atr and (len(hs) < 2 or len(ls) < 2):
            structure = "up" if move > 0 else "down"
    broke = None
    if hs and price > hs[-1]:
        broke = "up"
    elif ls and price < ls[-1]:
        broke = "down"
    gaps = _gaps(candles, 0.15 * atr)
    below = [g for g in gaps if g.hi < price]
    above = [g for g in gaps if g.lo > price]
    above_hs = [h for h in hs if h > price]
    below_ls = [x for x in ls if x < price]
    return Read(structure=structure, broke=broke,
                swing_high=min(above_hs) if above_hs else None,
                swing_low=max(below_ls) if below_ls else None,
                gap_below=max(below, key=lambda g: g.hi) if below else None,
                gap_above=min(above, key=lambda g: g.lo) if above else None)


def fmt(v: float) -> str:
    return f"{v:.6g}" if abs(v) < 1000 else f"{v:,.2f}".replace(",", " ")


def explain(symbol: str, up: bool, r: Read, *, tf: str, ema_with: bool, macd_with: bool, macd_growing: bool,
            rsi: float, risks: Sequence[str], target: str | None = None, stop: str | None = None,
            plan: str | None = None) -> str:
    """A few plain sentences: structure → imbalance / levels → momentum → plan → risks."""
    parts: list[str] = [f"Технический анализ {symbol} на таймфрейме {tf}."]
    if r.structure == "down":
        s = "Структура нисходящая: цена обновляет минимумы, а каждый новый максимум ниже предыдущего"
    elif r.structure == "up":
        s = "Структура восходящая: цена обновляет максимумы, а каждый откат заканчивается выше предыдущего"
    else:
        s = "Чёткого тренда нет, цена ходит в диапазоне"
    if r.broke == "down":
        s += ", последней свечой пробит ближайший минимум — продавцы перехватили инициативу"
    elif r.broke == "up":
        s += ", последней свечой пробит ближайший максимум — покупатели перехватили инициативу"
    parts.append(s + ".")

    gap = r.gap_below if not up else r.gap_above
    if gap is not None:
        where = "Снизу" if not up else "Сверху"
        parts.append(f"{where} остался незакрытый имбаланс {fmt(gap.lo)}–{fmt(gap.hi)}: эту зону цена прошла "
                     f"импульсом и часто возвращается, чтобы её закрыть.")
    else:
        lvl = r.swing_low if not up else r.swing_high
        if lvl is not None:
            parts.append(("Ближайшая поддержка" if not up else "Ближайшее сопротивление") +
                         f" — {fmt(lvl)}, до неё есть запас хода.")
        else:
            parts.append("Значимых уровней по ходу движения рядом нет, цене есть куда идти.")

    m = []
    m.append("скользящие средние EMA20/50 развёрнуты " + ("вверх" if up else "вниз") if ema_with
             else "скользящие средние ещё не развернулись, это сигнал против общего фона")
    if macd_with:
        m.append("импульс MACD " + ("усиливается" if macd_growing else "на стороне сделки"))
    else:
        m.append("импульс MACD пока против сделки")
    parts.append(m[0][0].upper() + m[0][1:] + ", " + m[1] + ".")

    if plan is None:
        plan = "Поэтому работаем " + ("на понижение" if not up else "на повышение")
        if target:
            plan += f": тейк — {target}"
        if stop:
            plan += f", стоп — {stop}"
    parts.append(plan + ".")

    notes = list(risks)
    if not up and rsi < 30 and not any("RSI" in x for x in notes):
        notes.append(f"RSI {rsi:.0f}, рынок перепродан, возможен откат")
    if up and rsi > 70 and not any("RSI" in x for x in notes):
        notes.append(f"RSI {rsi:.0f}, рынок перекуплен, возможен откат")
    if notes:
        parts.append("Учти риски: " + "; ".join(notes) + ".")
    return " ".join(parts)
