"""Technical indicators on plain Python lists (no numpy dependency, exact enough for 300-candle windows).

Definitions:
  SMA(n)   arithmetic mean of the last n closes
  EMA(n)   exponential mean, alpha = 2/(n+1), seeded with the SMA of the first n values
  RSI(n)   Wilder's RSI (smoothed average gain / loss)
  MACD     EMA(12) - EMA(26); signal = EMA(9) of MACD; histogram = MACD - signal
  ATR(n)   Wilder's average of the true range max(h-l, |h-prev_c|, |l-prev_c|)
  swings   fractal highs/lows: a bar higher (lower) than `k` bars on each side
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence


def sma(values: Sequence[float], n: int) -> float | None:
    if n <= 0 or len(values) < n:
        return None
    return sum(values[-n:]) / n


def ema_series(values: Sequence[float], n: int) -> list[float]:
    """EMA for every point from index n-1 on (shorter input -> empty list)."""
    if n <= 0 or len(values) < n:
        return []
    k = 2 / (n + 1)
    e = sum(values[:n]) / n
    out = [e]
    for v in values[n:]:
        e = v * k + e * (1 - k)
        out.append(e)
    return out


def ema(values: Sequence[float], n: int) -> float | None:
    s = ema_series(values, n)
    return s[-1] if s else None


def rsi(values: Sequence[float], n: int = 14) -> float | None:
    if len(values) <= n:
        return None
    gains = losses = 0.0
    for a, b in zip(values[:n], values[1:n + 1]):
        d = b - a
        gains += max(d, 0.0)
        losses += max(-d, 0.0)
    avg_g, avg_l = gains / n, losses / n
    for a, b in zip(values[n:], values[n + 1:]):
        d = b - a
        avg_g = (avg_g * (n - 1) + max(d, 0.0)) / n
        avg_l = (avg_l * (n - 1) + max(-d, 0.0)) / n
    if avg_l == 0:
        return 100.0 if avg_g > 0 else 50.0
    return 100.0 - 100.0 / (1.0 + avg_g / avg_l)


@dataclass(frozen=True)
class Macd:
    macd: float
    signal: float
    hist: float
    prev_hist: float


def macd(values: Sequence[float], fast: int = 12, slow: int = 26, sig: int = 9) -> Macd | None:
    if len(values) < slow + sig + 1:
        return None
    ef, es = ema_series(values, fast), ema_series(values, slow)
    ef = ef[len(ef) - len(es):]                       # align to the slow series
    line = [a - b for a, b in zip(ef, es)]
    sl = ema_series(line, sig)
    if len(sl) < 2:
        return None
    line = line[len(line) - len(sl):]
    return Macd(macd=line[-1], signal=sl[-1], hist=line[-1] - sl[-1], prev_hist=line[-2] - sl[-2])


def atr(highs: Sequence[float], lows: Sequence[float], closes: Sequence[float], n: int = 14) -> float | None:
    if not (len(highs) == len(lows) == len(closes)) or len(closes) < n + 1:
        return None
    trs = [max(h - lo, abs(h - pc), abs(lo - pc)) for h, lo, pc in zip(highs[1:], lows[1:], closes[:-1])]
    a = sum(trs[:n]) / n
    for tr in trs[n:]:
        a = (a * (n - 1) + tr) / n
    return a


def swing_levels(highs: Sequence[float], lows: Sequence[float], k: int = 3) -> tuple[list[float], list[float]]:
    """(resistances, supports) from fractal swing points, most recent last."""
    res, sup = [], []
    for i in range(k, len(highs) - k):
        h, lo = highs[i], lows[i]
        if all(h > highs[j] for j in range(i - k, i + k + 1) if j != i):
            res.append(h)
        if all(lo < lows[j] for j in range(i - k, i + k + 1) if j != i):
            sup.append(lo)
    return res, sup


def nearest_above(levels: Sequence[float], price: float) -> float | None:
    above = [x for x in levels if x > price]
    return min(above) if above else None


def nearest_below(levels: Sequence[float], price: float) -> float | None:
    below = [x for x in levels if x < price]
    return max(below) if below else None


def resample(candles: Sequence, factor: int) -> list:
    """Merge `factor` consecutive candles (objects with t,o,h,l,c) into one; drops an incomplete tail group."""
    from ..brokers.base import Candle
    out = []
    usable = len(candles) - len(candles) % factor
    for i in range(0, usable, factor):
        g = candles[i:i + factor]
        out.append(Candle(t=g[0].t, o=g[0].o, h=max(c.h for c in g), l=min(c.l for c in g), c=g[-1].c))
    return out
