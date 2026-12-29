from app.brokers.base import Candle
from app.trading.levels import analyze_levels, grade_levels
from app.trading.signal_engine import NoSignal
from tests.helpers import trend_candles

NOW = 1_800_000_000_000


def _up():
    htf = trend_candles(120, 300_000, 100.0, 0.08, NOW - 60_000, wiggle=0.03)
    ltf = trend_candles(120, 60_000, htf[-1].c, 0.02, NOW - 60_000, wiggle=0.008)
    return htf, ltf


def test_long_signal_has_levels_on_the_right_sides():
    htf, ltf = _up()
    s = analyze_levels("BTC", htf, ltf, NOW, "15m", max_age_ms=180_000, market="futures")
    assert not isinstance(s, NoSignal), getattr(s, "reasons", None)
    assert s.direction == "long" and s.stop_loss < s.entry < s.take_profit
    assert s.timeframe == "5m/1m" and "LONG" in s.summary


def test_stale_quotes_give_no_signal():
    htf, ltf = _up()
    assert isinstance(analyze_levels("BTC", htf, ltf, NOW + 600_000, "15m", max_age_ms=180_000, market="futures"), NoSignal)


def _bar(t, o, h, l, c):  # noqa: E741
    return Candle(t=t, o=o, h=h, l=l, c=c)


def test_grading_take_profit_first():
    ks = [_bar(0, 100, 101, 99.5, 100.5), _bar(60_000, 100.5, 102.1, 100.2, 102)]
    assert grade_levels("long", 100, 98, 102, ks, 0, 900_000, 60_000) == ("WIN", 102)


def test_grading_stop_first_and_both_in_one_bar_is_loss():
    assert grade_levels("short", 100, 102, 98, [_bar(0, 100, 102.5, 99, 101)], 0, 900_000, 60_000) == ("LOSS", 102)
    assert grade_levels("long", 100, 98, 102, [_bar(0, 100, 103, 97, 100)], 0, 900_000, 60_000) == ("LOSS", 98)


def test_grading_waits_then_exits_on_time():
    ks = [_bar(i * 60_000, 100, 100.5, 99.5, 100.2) for i in range(5)]
    assert grade_levels("long", 100, 98, 102, ks, 0, 300_000, 60_000) == ("WIN", 100.2)
    assert grade_levels("long", 100, 98, 102, ks[:3], 0, 300_000, 60_000) is None
