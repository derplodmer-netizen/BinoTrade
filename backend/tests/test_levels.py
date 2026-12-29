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
    s = analyze_levels("BTC", htf, ltf, NOW, "intraday", max_age_ms=180_000, market="futures")
    assert not isinstance(s, NoSignal), getattr(s, "reasons", None)
    assert s.direction == "long" and s.stop_loss < s.entry < s.take_profit
    assert (s.take_profit - s.entry) >= 1.2 * (s.entry - s.stop_loss) - 1e-9
    assert s.timeframe == "15m/5m" and "LONG" in s.summary
    assert 30 <= s.eta_min <= 300
    assert "Структура восходящая" in s.basis and "на повышение" in s.basis


def test_stale_quotes_give_no_signal():
    htf, ltf = _up()
    assert isinstance(analyze_levels("BTC", htf, ltf, NOW + 600_000, "intraday", max_age_ms=180_000, market="futures"), NoSignal)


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


def test_imbalance_and_structure_read():
    from app.trading.narrative import read_chart
    ks = [_bar(i * 60_000, 100 - i, 100.5 - i, 99 - i, 99.2 - i) for i in range(10)]
    # a strong drop: candle 11 leaves a gap between candle 10's low and candle 12's high
    ks += [_bar(600_000, 90, 90.3, 89.5, 89.6), _bar(660_000, 89.6, 89.7, 86, 86.2), _bar(720_000, 86.2, 87.5, 85, 85.5)]
    r = read_chart(ks, atr=1.0)
    assert r.gap_above is not None and r.gap_above.lo == 87.5 and r.gap_above.hi == 89.5
    assert r.broke == "down" or r.structure in ("down", "range")


def test_futures_feed_symbol_split():
    import pytest
    pytest.importorskip("httpx")
    from app.brokers.bybit import candidates, split
    assert split("1000PEPE") == ("PEPE", 1000) and split("btc") == ("BTC", 1)
    assert candidates("1000PEPE") == ["1000PEPEUSDT", "PEPE1000USDT"]


def test_signals_accept_official_pairs_bot_does_not():
    from app.brokers.base import AssetInfo
    from app.trading.scanner import filter_assets
    fin = AssetInfo(asset_id=7, symbol="USD/CAD", type="currency", is_otc=False, payout=92, min_expiry=60,
                    max_expiry=900, open=True, tradable=False, reason="not_otc")
    assert filter_assets([fin], min_payout=80, expiry_sec=60) == []
    assert filter_assets([fin], min_payout=80, expiry_sec=60, signals=True) == [fin]
