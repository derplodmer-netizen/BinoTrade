"""Stage 2: OTC pair catalog, BinoDex quotes and balances."""
from __future__ import annotations

import json
import pathlib
from datetime import timedelta

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.brokers.binodex import market as mkt
from app.brokers.binodex.client import BinoDexClient
from app.brokers.binodex.crypto import TokenCipher
from app.brokers.binodex.errors import BinoDexBadResponse
from app.brokers.binodex.market import BinoDexFeed, OtcCatalog, hub_key
from app.brokers.binodex.types import BinaryPair, parse_candles
from app.config import Settings
from app.db import close_db, init_db, session_scope
from app.market.hub import MarketHub
from app.models import BinoDexPair, BrokerAccount, User
from app.services.broker_accounts import BrokerAccountService
from app.services.signals import analyze
from tests.binodex_fake import CLIENT_ID, CLIENT_SECRET, FakeBinoDex
from tests.test_api import TOKEN, make_init_data

API = "https://api.binodex.test/v1"
LIVE = json.loads((pathlib.Path(__file__).parent / "fixtures" / "binodex_live_2026-11-03.json").read_text())
OTC_EURUSD, MARKET_EURUSD = 1605169136, 24580260


class Clock:
    def __init__(self, t: float = 1793716400.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(mkt.time, "time", c)        # also drives MarketHub freshness (same module)
    return c


@pytest.fixture
def fake(clock):
    f = FakeBinoDex()
    f.clock = clock
    return f


@pytest.fixture
def bclient(fake):
    return BinoDexClient(CLIENT_ID, CLIENT_SECRET, API, transport=fake.transport())


@pytest.fixture
async def db(tmp_path):
    await init_db(f"sqlite+aiosqlite:///{tmp_path}/m.db", "simulated")
    async with session_scope() as s:
        s.add(User(id=1))
    yield
    await close_db()


@pytest.fixture
def catalog(bclient):
    return OtcCatalog(bclient, expiry_sec=15, min_payout=85, refresh_sec=60)


# ====================================================================== parsing (live shapes)
def test_live_pairs_parse_and_otc_flag():
    pairs = [BinaryPair.parse(p) for p in LIVE["pairs_binary_sample"]]
    by_id = {p.id: p for p in pairs}
    assert by_id[MARKET_EURUSD].is_otc is False            # key absent on market pairs
    assert by_id[OTC_EURUSD].is_otc is True
    assert by_id[MARKET_EURUSD].symbol == by_id[OTC_EURUSD].symbol == "EUR/USD"
    assert by_id[OTC_EURUSD].allows_expiry(15) and not by_id[OTC_EURUSD].allows_expiry(10)


def test_live_candles_parse():
    rows = parse_candles(LIVE["chart_otc_5s"])
    assert [r.t for r in rows] == [1793716380000, 1793716385000] and rows[-1].c == 1.14064
    assert parse_candles({"candles": LIVE["chart_market_1m"]})[0].c == 1.1188
    assert parse_candles([[1, "x", 1, 1, 1], [2, 1, 1, 1, 1.5]])[0].c == 1.5    # broken row skipped
    with pytest.raises(BinoDexBadResponse):
        parse_candles("nope")


async def test_client_chart_sends_start_time_and_reports_live_errors(fake, bclient, clock):
    rows = await bclient.get_chart(OTC_EURUSD, "5s", int(clock() * 1000) - 20_000, 5)
    _, path, _, _ = fake.calls[-1]
    assert path == "/broker/chart" and len(rows) == 5
    with pytest.raises(Exception) as e:
        await bclient.get_chart(1, "5s", int(clock() * 1000), 2)
    assert getattr(e.value, "message", "") == "Unknown asset"


async def test_get_pairs_skips_broken_rows(fake, bclient):
    fake.pairs = fake.pairs[:2] + [{"id": "x"}, {"symbol": "NOID"}]
    assert [p.id for p in await bclient.get_pairs()] == [MARKET_EURUSD, OTC_EURUSD]


# ====================================================================== catalog
async def test_catalog_keeps_only_otc_by_asset_id(db, catalog):
    await catalog.refresh()
    ids = {p.id for p in catalog.all()}
    assert OTC_EURUSD in ids and MARKET_EURUSD not in ids
    assert all(p.is_otc for p in catalog.all())


async def test_catalog_eligibility_reasons(db, catalog):
    assert catalog.check(OTC_EURUSD).reason == "stale_catalog"          # nothing loaded yet
    await catalog.refresh()
    assert catalog.check(OTC_EURUSD) is None
    assert catalog.check(MARKET_EURUSD).reason == "unknown"            # market pair never enters the catalog
    assert catalog.check(111).reason == "expiry"                       # min 30s, expiry 15s
    assert catalog.check(111, expiry_sec=30) is None
    assert catalog.check(OTC_EURUSD, expiry_sec=10).reason == "expiry"  # API floor: 15 s on OTC
    assert catalog.check(222).reason == "closed"
    assert catalog.check(1435321885).reason == "payout"
    eligible = [p.id for p in catalog.eligible()]
    assert eligible[:2] == [364060136, OTC_EURUSD]                     # payout desc, then id
    assert 111 not in eligible and 222 not in eligible and 1435321885 not in eligible


async def test_payout_and_expiry_follow_latest_list(db, catalog, fake):
    await catalog.refresh()
    for p in fake.pairs:
        if p["id"] == OTC_EURUSD:
            p["payout"], p["min_timeframe"] = 80, 30
    await catalog.refresh()
    assert catalog.get(OTC_EURUSD).payout == 80
    assert catalog.check(OTC_EURUSD).reason == "expiry"


async def test_catalog_goes_stale_and_stops_offering_pairs(db, catalog, monkeypatch):
    await catalog.refresh()
    real = mkt.time.monotonic
    monkeypatch.setattr(mkt.time, "monotonic", lambda: real() + 3 * 60 + 1)
    assert not catalog.fresh and catalog.eligible() == []


async def test_catalog_persists_and_marks_unlisted(db, catalog, fake, bclient):
    await catalog.refresh()
    fake.pairs = [p for p in fake.pairs if p["id"] != 364060136]
    await catalog.refresh()
    async with session_scope() as s:
        rows = {r.asset_id: r for r in (await s.execute(select(BinoDexPair))).scalars()}
    assert MARKET_EURUSD not in rows                                   # market pairs are not stored
    assert rows[364060136].listed is False and rows[OTC_EURUSD].listed is True
    restored = OtcCatalog(bclient, 15, 85)
    await restored.load_saved()
    assert restored.get(OTC_EURUSD).payout == 96 and restored.get(364060136) is None
    assert restored.eligible() == []                                    # saved list is not trusted for trading


# ====================================================================== feed
@pytest.fixture
async def feed(db, catalog, bclient, clock):
    await catalog.refresh()
    f = BinoDexFeed(bclient, catalog, MarketHub(), watchlist_size=3, poll_sec=0)
    f._now = mkt.time.time          # follows the test clock
    return f


async def test_watchlist_is_top_eligible(feed):
    await feed.sync_watchlist()
    assert feed.watchlist == [364060136, OTC_EURUSD, 759228819]


async def test_warmup_seeds_closed_candles_only(feed, fake, clock):
    await feed.sync_watchlist()
    closed = feed.prices(OTC_EURUSD, 1000)
    assert len(closed) == mkt.WARMUP_CANDLES + 1
    last_tick = feed.hub.last(hub_key(OTC_EURUSD))
    forming_open = int(clock() * 1000) // 5000 * 5000
    assert last_tick.ts * 1000 == forming_open                         # close time of the last closed candle
    assert feed.current[OTC_EURUSD][0] == fake.price(OTC_EURUSD, forming_open)
    assert analyze("EUR/USD", feed.prices(OTC_EURUSD)) is not None    # enough data for the signal


async def test_poll_pushes_each_closed_candle_once(feed, clock):
    await feed.sync_watchlist()
    n = len(feed.prices(OTC_EURUSD, 1000))
    await feed.tick()
    assert len(feed.prices(OTC_EURUSD, 1000)) == n                     # same candle: nothing new
    clock.t += 5
    await feed.tick()
    await feed.tick()
    assert len(feed.prices(OTC_EURUSD, 1000)) == n + 1
    clock.t += 17                                                       # missed polls: catch up in order
    await feed.tick()
    ts = [t.ts for t in feed.hub._ticks[hub_key(OTC_EURUSD)]]
    assert len(ts) == n + 4 and ts == sorted(ts) and len(set(ts)) == len(ts)
    assert feed.is_fresh(OTC_EURUSD, 15) and feed.hub.connected


async def test_quotes_are_keyed_by_asset_id_not_symbol(feed, catalog, fake):
    fake.pairs.append({**next(p for p in fake.pairs if p["id"] == OTC_EURUSD), "id": 999, "payout": 97})
    await catalog.refresh()
    await feed.sync_watchlist()
    assert 999 in feed.watchlist and OTC_EURUSD in feed.watchlist
    assert feed.prices(999) != feed.prices(OTC_EURUSD)                 # same symbol, separate series


async def test_quotes_go_stale_without_data(feed, fake, clock):
    await feed.sync_watchlist()
    fake.fail["/broker/chart"] = httpx.ConnectError("down")
    clock.t += 30
    await feed.tick()
    assert not feed.is_fresh(OTC_EURUSD, 15) and feed.hub.connected is False


async def test_rate_limit_pauses_polling(feed, fake, clock):
    await feed.sync_watchlist()
    fake.fail["/broker/chart"] = httpx.Response(429, json={"error": {"message": "Too many requests"}})
    await feed.tick()
    calls = fake.count("/broker/chart")
    del fake.fail["/broker/chart"]
    await feed.tick()
    assert fake.count("/broker/chart") == calls                        # paused for 30s


async def test_feed_hub_is_separate_from_main_hub(feed):
    main = MarketHub()
    await feed.sync_watchlist()
    await feed.tick()
    assert main.provider_name == "none" and main.prices(hub_key(OTC_EURUSD)) == []
    assert feed.hub.provider_name == "binodex-otc"


# ====================================================================== balances
@pytest.fixture
def svc(bclient):
    return BrokerAccountService(bclient, TokenCipher(Fernet.generate_key().decode()))


async def _link(svc, fake, uid=1):
    await svc.send_code("trader@example.com")
    await svc.link(uid, "trader@example.com", fake.codes["trader@example.com"])


async def test_balances_keep_demo_and_real_apart(db, svc, fake):
    fake.balances = {**fake.balances, "real": {"available": 12.5, "held": 2.5, "total": 15},
                     "demo": {"available": 9000, "held": 1000, "total": 10000}}
    await _link(svc, fake)
    b = await svc.balances(1)
    assert b["demo"] == {"available": 9000.0, "held": 1000.0, "total": 10000.0}
    assert b["real"] == {"available": 12.5, "held": 2.5, "total": 15.0}
    assert b["min_trade_amount"] == 1.0


async def test_balance_retries_once_after_token_rejection(db, svc, fake):
    await _link(svc, fake)
    fake.access.clear()                                                # token revoked server-side
    b = await svc.balances(1)
    assert b["demo"]["total"] == 10000.0 and fake.count("/broker/user-auth/refresh") == 1


# ====================================================================== HTTP API
@pytest.fixture
def api(tmp_path, fake, clock, monkeypatch):
    from app.brokers.binodex import client as client_mod
    transport = fake.transport()

    class TestClientCls(client_mod.BinoDexClient):
        def __init__(self, *a, **kw):
            super().__init__(*a, transport=transport, **kw)
    monkeypatch.setattr(client_mod, "BinoDexClient", TestClientCls)
    from app.main import create_app
    settings = Settings(bot_token=TOKEN, database_url=f"sqlite+aiosqlite:///{tmp_path}/api.db",
                        market_provider="simulated", trade_expiry_sec=10, log_dir=str(tmp_path),
                        binodex_client_id=CLIENT_ID, binodex_client_secret=CLIENT_SECRET,
                        binodex_token_key=Fernet.generate_key().decode(), binodex_poll_sec=60)
    app = create_app(settings, with_bot=False)
    with TestClient(app) as c:
        yield c, app


def _h(uid=42):
    return {"X-Init-Data": make_init_data(uid)}


def _wait_catalog(app):
    import time as _t
    deadline = _t.monotonic() + 5
    while not app.state.binodex_market["catalog"].fresh and _t.monotonic() < deadline:
        _t.sleep(0.05)


def test_api_pairs_lists_eligible_otc_only(api):
    c, app = api
    _wait_catalog(app)
    body = c.get("/api/broker/binodex/pairs", headers=_h()).json()
    ids = [i["asset_id"] for i in body["items"]]
    assert body["catalog_fresh"] and body["expiry_sec"] == 15
    assert OTC_EURUSD in ids and MARKET_EURUSD not in ids and 111 not in ids
    assert app.state.hub.provider_name == "simulated"                  # main quotes untouched


def test_api_balance_separate_and_no_tokens(api, fake):
    c, _ = api
    c.post("/api/broker/binodex/send-code", json={"email": "trader@example.com"}, headers=_h())
    c.post("/api/broker/binodex/link", json={"email": "trader@example.com", "code": "123456"}, headers=_h())
    r = c.get("/api/broker/binodex/balance", headers=_h())
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body) >= {"demo", "real", "min_trade_amount"} and body["tradable"] == ["demo"]
    for tok in list(fake.access) + list(fake.refresh):
        assert tok not in r.text
    r = c.get("/api/broker/binodex/balance", headers=_h(43))                           # not linked
    assert r.status_code == 409 and r.json()["code"] == "relink_required"


async def test_relinked_account_status_is_reported(db, svc, fake):
    await _link(svc, fake)
    async with session_scope() as s:
        acc = await s.get(BrokerAccount, (1, "binodex"))
        acc.access_expires_at -= timedelta(hours=2)
    fake.refresh.clear()
    with pytest.raises(Exception):
        await svc.balances(1)
    assert (await svc.status(1)).status == "relink_required"


async def test_quotes_stay_fresh_when_the_pc_clock_is_wrong(feed, clock, monkeypatch):
    """Regression: on a computer whose wall clock is minutes off, every pair looked stale ("no pairs")."""
    await feed.sync_watchlist()
    await feed.tick()
    assert feed.is_fresh(OTC_EURUSD, 15)
    monkeypatch.setattr(mkt.time, "time", lambda: clock.t - 600)    # wall clock 10 minutes behind BinoDex
    await feed.tick()
    assert feed.is_fresh(OTC_EURUSD, 15)


async def test_ensure_ready_loads_quotes_on_demand(db, catalog, bclient, clock):
    f = BinoDexFeed(bclient, catalog, MarketHub(), watchlist_size=3, poll_sec=0)
    f._now = mkt.time.time
    assert not f.is_fresh(OTC_EURUSD, 15)                            # background loop never ran
    assert await f.ensure_ready() == 3
    assert f.is_fresh(OTC_EURUSD, 15) and len(f.prices(OTC_EURUSD)) >= 40
