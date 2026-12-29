"""Indicators, SignalEngine, scanner filters, and the ported Binodex pure modules (types, crypto)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.brokers.base import AssetInfo
from app.brokers.binodex.crypto import TokenCipher
from app.brokers.binodex.errors import BinoDexBadResponse, BinoDexRelinkRequired
from app.brokers.binodex.types import (
    BinaryPair,
    BrokerTrade,
    Restrictions,
    parse_candles,
    ts_seconds,
)
from app.brokers.mock import MockBrokerAdapter
from app.trading import indicators as ta
from app.trading.scanner import AssetScanner, filter_assets
from app.trading.signal_engine import NoSignal, OptionSignal, analyze_option

from .helpers import FakeClock, run, trend_candles

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "binodex_live_2026-11-03.json").read_text())
NOW = 1_800_000_000_000


# ------------------------------------------------------------------ indicators
def test_sma_ema_rsi_basics():
    xs = [float(i) for i in range(1, 31)]
    assert ta.sma(xs, 5) == 28.0
    assert ta.ema([2.0] * 30, 10) == pytest.approx(2.0)
    assert ta.rsi(xs, 14) == 100.0
    assert ta.rsi(list(reversed(xs)), 14) == pytest.approx(0.0)
    assert ta.rsi([1.0, 2.0], 14) is None


def test_rsi_wilder_reference_value():
    # Classic Wilder example (closes from "New Concepts in Technical Trading Systems"), RSI(14) ~ 70.5
    closes = [44.34, 44.09, 44.15, 43.61, 44.33, 44.83, 45.10, 45.42, 45.84, 46.08, 45.89, 46.03, 45.61, 46.28,
              46.28]
    assert ta.rsi(closes, 14) == pytest.approx(70.53, abs=0.1)


def test_macd_and_atr():
    up = [100 + i * 0.5 for i in range(60)]
    m = ta.macd(up)
    assert m is not None and m.macd > 0
    highs = [x + 1 for x in up]
    lows = [x - 1 for x in up]
    assert ta.atr(highs, lows, up, 14) == pytest.approx(2.0, abs=0.01)


def test_swing_levels():
    highs = [1, 2, 3, 9, 3, 2, 1, 2, 3, 2, 1]
    lows = [0, 1, 2, 3, 2, 1, -5, 1, 2, 1, 0]
    res, sup = ta.swing_levels(highs, lows, 3)
    assert 9 in res and -5 in sup


# ------------------------------------------------------------------ SignalEngine
def _uptrend():
    htf = trend_candles(120, 60_000, 1.0800, 0.00012, NOW, wiggle=0.00004)
    # 5s: uptrend with a pullback-free but not overbought shape (alternating steps keep RSI in range)
    ltf = []
    from app.brokers.base import Candle
    p = htf[-1].c
    for i in range(120):
        step = 0.000020 if i % 3 else -0.000025
        o, c = p, p + step
        ltf.append(Candle(t=NOW - (120 - i) * 5000, o=o, h=max(o, c) + 0.000005, l=min(o, c) - 0.000005, c=c))
        p = c
    return htf, ltf


def test_signal_generated_on_clear_uptrend():
    htf, ltf = _uptrend()
    res = analyze_option("EUR/USD", htf, ltf, 60, NOW)
    assert isinstance(res, OptionSignal), getattr(res, "reasons", None)
    assert res.direction == "up" and res.risk in ("LOW", "MEDIUM", "HIGH")
    assert "не гарантирует" in res.summary and "Технический анализ EUR/USD" in res.basis


def test_no_signal_without_history():
    res = analyze_option("EUR/USD", [], [], 60, NOW)
    assert isinstance(res, NoSignal) and "истории" in res.reasons[0]


def test_no_signal_on_flat_market():
    flat_h = trend_candles(120, 60_000, 1.08, 0.0, NOW)
    flat_l = trend_candles(120, 5_000, 1.08, 0.0, NOW)
    assert isinstance(analyze_option("EUR/USD", flat_h, flat_l, 60, NOW), NoSignal)


def test_no_signal_on_stale_quotes():
    htf, ltf = _uptrend()
    assert "устарели" in analyze_option("EUR/USD", htf, ltf, 60, NOW + 120_000).reasons[0]


def test_disagreeing_lower_timeframe_weakens_signal():
    htf, ltf = _uptrend()
    clear = analyze_option("EUR/USD", htf, ltf, 60, NOW)
    ltf_down = trend_candles(120, 5_000, htf[-1].c, -0.00002, NOW, wiggle=0.000004)
    mixed = analyze_option("EUR/USD", htf, ltf_down, 60, NOW)
    assert isinstance(clear, OptionSignal)
    if isinstance(mixed, OptionSignal):
        assert mixed.strength < clear.strength and mixed.risk != "LOW"


def test_falls_back_to_1m_when_5s_history_is_short():
    htf, ltf = _uptrend()
    res = analyze_option("EUR/USD", htf, ltf[:5], 60, NOW)
    assert isinstance(res, OptionSignal) and res.timeframe == "1m" and res.direction == "up"


# ------------------------------------------------------------------ scanner
def _a(i, payout, **kw):
    base = dict(asset_id=i, symbol=f"S{i}", type="currency", is_otc=True, payout=payout, min_expiry=15,
                max_expiry=3600, open=True, tradable=True)
    base.update(kw)
    return AssetInfo(**base)


def test_filter_assets_payout_floor_and_expiry():
    assets = [_a(1, 92), _a(2, 79), _a(3, None), _a(4, 90, max_expiry=30), _a(5, 85, tradable=False), _a(6, 88)]
    out = filter_assets(assets, min_payout=80, expiry_sec=60, disabled={"6"})
    assert [a.asset_id for a in out] == [1]


def test_scanner_on_mock_returns_real_analysis_only():
    clock = FakeClock()
    mock = MockBrokerAdapter(clock=clock.time, sleep=clock.sleep)
    assets = run(mock.assets(1, 60, 80))
    cands = filter_assets(assets, min_payout=80, expiry_sec=60)
    assert all("MOCK" in a.symbol for a in cands)
    assert all(a.payout >= 80 for a in cands)
    best, reasons, errors = run(AssetScanner().best(mock, cands, 60, int(clock.time() * 1000)))
    assert errors == 0
    assert best is not None or reasons            # either a signal or explicit reasons, never silence


# ------------------------------------------------------------------ ported Binodex types (live fixture)
def test_live_pairs_parse_and_expiry_rules():
    pairs = [BinaryPair.parse(r) for r in FIXTURE["pairs_binary_sample"]]
    market, otc = pairs[0], pairs[1]
    assert not market.is_otc and otc.is_otc and market.symbol == otc.symbol and market.id != otc.id
    for sec in (60, 120, 180, 300):                   # BinoTrade expiries
        assert market.allows_expiry(sec) and otc.allows_expiry(sec)
    assert not otc.allows_expiry(10)                  # broker minimum 15 s


def test_live_chart_parse():
    candles = parse_candles(FIXTURE["chart_otc_5s"])
    assert candles and candles[0].t < candles[-1].t or len(candles) == 1


def test_unknown_restrictions_never_mean_allowed():
    r = Restrictions.parse(None)
    assert r.can_trade is False and r.otc_disabled is True


def test_trade_parse_ms_timestamps_and_bad_action():
    t = BrokerTrade.parse({"id": 1, "asset_id": 2, "action": "up", "amount": 5, "open_price": 1.1,
                           "open_timestamp": 1_756_296_000_000, "profit": -5})
    assert t.open_ts == 1_756_296_000 and t.closed
    assert ts_seconds(True) is None
    with pytest.raises(BinoDexBadResponse):
        BrokerTrade.parse({"id": 1, "asset_id": 2, "action": "sideways", "amount": 5, "open_price": 1.1})


def test_token_cipher_rotation_and_lost_key():
    from cryptography.fernet import Fernet
    old, new = Fernet.generate_key().decode(), Fernet.generate_key().decode()
    enc = TokenCipher(old).encrypt("secret-token")
    assert TokenCipher(f"{new},{old}").decrypt(enc) == "secret-token"
    with pytest.raises(BinoDexRelinkRequired):
        TokenCipher(new).decrypt(enc)


def test_signal_grading_on_close_candle():
    from app.brokers.base import Candle
    from app.trading.signal_engine import grade
    ks = [Candle(t=1000 + i * 5000, o=1.0, h=1.0, l=1.0, c=1.0 + i * 0.001) for i in range(10)]
    close_ms = 1000 + 6 * 5000          # candle #5 ends exactly at the close
    assert grade("up", 1.0, ks, close_ms) == ("WIN", ks[5].c)
    assert grade("down", 1.0, ks, close_ms)[0] == "LOSS"
    assert grade("up", ks[5].c, ks, close_ms)[0] == "DRAW"
    assert grade("up", 1.0, ks, close_ms + 60_000) is None      # candles do not reach the close yet


def test_deposit_tokens_proportional_to_amount():
    import pathlib
    src = pathlib.Path(__file__).parent.parent / "app" / "services" / "misc.py"
    code = src.read_text()
    fn = code[code.index("def deposit_tokens"):code.index("async def confirm_deposit")]
    ns: dict = {}
    exec(fn, ns)
    dt = ns["deposit_tokens"]
    assert dt(50, 1, 0) == 50
    assert dt(49.99, 2, 10) == 108          # whole dollars only
    assert dt(None, 1, 5) == 5 and dt(-3, 1, 0) == 0
