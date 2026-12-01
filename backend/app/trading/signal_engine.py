"""SignalEngine for OPTIONS: "trend confluence" scoring on real broker candles.

Every indicator votes for UP or DOWN with a weight; the direction is the side with more weight and the strength
is how one-sided the vote is. Conflicting or unfavourable conditions do not hide the signal, they lower its
strength and raise its risk level, and they are listed in the basis so the user sees them.

A signal is NOT produced only when there is nothing honest to say:
  * not enough candles, or the quotes are stale;
  * a dead flat or a disorderly market (ATR outside [VOL_MIN, VOL_MAX]);
  * the votes cancel out (strength below MIN_STRENGTH).

Inputs: closed 1-minute candles (>= 60) and closed 5-second candles (>= 30) of the same instrument, from the broker
that will execute the trade. When the broker returns too few 5s candles, the last 1m candles stand in for the
lower timeframe (marked in the timeframe label).

Votes (UP side shown, DOWN is the mirror), total weight 10:
  EMA20 vs EMA50 on 1m (3), close vs EMA50 (1), MACD histogram sign (2) and growth (1),
  EMA8 vs EMA21 on the lower timeframe (2), last 6 lower-timeframe candles' move (1).
Risk factors (lower strength / raise risk): RSI stretched, nearby swing level against the move, a spike candle.

Indicators describe past movement; the text says so explicitly.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Sequence

from . import indicators as ta

STRATEGY = "trend_confluence_v1"
HTF_MIN = 60
LTF_MIN = 30
MIN_STRENGTH = 58       # below this the votes are too mixed to call a direction
VOL_MIN = 0.000005      # 0.0005 % per minute: dead flat market below this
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
    if len(htf) < HTF_MIN:
        return NoSignal(symbol, [f"Недостаточно истории котировок (1m: {len(htf)}/{HTF_MIN})"])
    tf_label = "1m/5s"
    if len(ltf) < LTF_MIN:
        ltf, tf_label = htf, "1m"
    if now_ms - ltf[-1].t > (MAX_DATA_AGE_MS + 5_000 if tf_label == "1m/5s" else 150_000):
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

    vol = a / price
    if vol < VOL_MIN:
        return NoSignal(symbol, [f"Рынок стоит на месте (ATR {vol * 100:.4f}% за минуту)"])
    if vol > VOL_MAX:
        return NoSignal(symbol, [f"Слишком высокая волатильность (ATR {vol * 100:.2f}% за минуту)"])

    def sign(x: float) -> int:
        return (x > 0) - (x < 0)

    growing = abs(m.hist) > abs(m.prev_hist) and sign(m.hist) == sign(m.prev_hist)
    votes = {
        "ema_trend_1m": (3, sign(e20 - e50)),
        "price_vs_ema50": (1, sign(hc[-1] - e50)),
        "macd_side": (2, sign(m.hist)),
        "macd_growing": (1, sign(m.hist) if growing else 0),
        "ema_trend_ltf": (2, sign(e8 - e21)),
        "ltf_momentum": (1, sign(lc[-1] - lc[-7])),
    }
    total = sum(w for w, _ in votes.values())
    score = sum(w * v for w, v in votes.values())
    if score == 0:
        return NoSignal(symbol, ["Индикаторы противоречат друг другу — направление не определено"])
    up = score > 0
    direction = "up" if up else "down"
    agree = {k: v == (1 if up else -1) for k, (_, v) in votes.items()}

    # risk factors: shown to the user, each lowers the strength
    risks: list[str] = []
    if up and r > 72:
        risks.append(f"RSI {r:.0f}: рынок перекуплен")
    if not up and r < 28:
        risks.append(f"RSI {r:.0f}: рынок перепродан")
    res, sup = ta.swing_levels(hh, hl, 3)
    level = ta.nearest_above(res, price) if up else ta.nearest_below(sup, price)
    room = abs(level - price) / a if level is not None else None
    if room is not None and room < 0.5:
        risks.append(("рядом сопротивление " if up else "рядом поддержка ") + _fmt(level))
    if hh[-1] - hl[-1] > 3 * a:
        risks.append("последняя минута — резкий всплеск")

    strength = round(50 + 50 * abs(score) / total) - 6 * len(risks)
    strength = max(0, min(100, strength))
    if strength < MIN_STRENGTH:
        why = "Индикаторы расходятся" + (f", к тому же {', '.join(risks)}" if risks else "")
        return NoSignal(symbol, [why + " — уверенного направления нет"])
    if strength >= 85 and not risks and vol <= VOL_HIGH:
        risk = "LOW"
    elif strength >= 70 and vol <= VOL_HIGH:
        risk = "MEDIUM"
    else:
        risk = "HIGH"

    n_agree = sum(agree.values())
    side = "вверх (UP)" if up else "вниз (DOWN)"
    lvl_txt = (f"ближайший уровень {_fmt(level)} в {room:.1f} ATR" if level is not None
               else "ближайших уровней в окне нет")
    basis = (f"1m: EMA20 {'выше' if e20 > e50 else 'ниже'} EMA50, MACD-гистограмма {_fmt(m.hist)}; "
             f"ATR {vol * 100:.3f}%/мин; {lvl_txt}. {tf_label.split('/')[-1]}: EMA8 "
             f"{'выше' if e8 > e21 else 'ниже'} EMA21, RSI {r:.0f}."
             + (f" Риски: {'; '.join(risks)}." if risks else ""))
    summary = (f"{symbol}: {n_agree} из {len(votes)} индикаторов за движение {side}, сила {strength}/100. "
               f"Индикаторы описывают прошлое движение и не гарантируют результат.")
    return OptionSignal(
        symbol=symbol, direction=direction, price=price, quote_ts_ms=int(ltf[-1].t), expiry_sec=expiry_sec,
        timeframe=tf_label, risk=risk, strength=strength, basis=basis, summary=summary,
        indicators={"ema20": e20, "ema50": e50, "macd_hist": m.hist, "atr": a, "atr_pct": vol, "rsi": r,
                    "ema8": e8, "ema21": e21, "level": level, "level_room_atr": room, "score": score,
                    "votes": agree, "risks": risks},
    )


def grade(direction: str, entry: float, candles, close_ms: int) -> tuple[str, float] | None:
    """WIN / LOSS / DRAW from the close of the last 5s candle that ends by close_ms; None on a data gap."""
    done = [k for k in candles if k.t + 5000 <= close_ms]
    if not done or done[-1].t + 10_000 < close_ms:      # no candle near the close: do not guess
        return None
    close_price = done[-1].c
    if close_price == entry:
        return "DRAW", close_price
    return ("WIN" if (close_price > entry) == (direction == "up") else "LOSS"), close_price
