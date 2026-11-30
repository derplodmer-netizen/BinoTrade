"""BinoDexBroker and engine integration on the mock BinoDex API (contract of the official broker-web).

These tests do NOT talk to the real BinoDex: see TEST_REPORT.md for what is verified where.
"""
from __future__ import annotations

import asyncio
import inspect

import httpx
import pytest
from cryptography.fernet import Fernet
from sqlalchemy import select

from app import db
from app.brokers.base import BrokerError
from app.brokers.binodex import market as mkt
from app.brokers.binodex.broker import BinoDexBroker, settled_from
from app.brokers.binodex.client import BinoDexClient
from app.brokers.binodex.crypto import TokenCipher
from app.brokers.binodex.market import BinoDexFeed, OtcCatalog, hub_key
from app.brokers.binodex.types import BrokerTrade
from app.brokers.demo import DemoBroker
from app.brokers.router import BrokerFatal, BrokerRouter, BrokerUncertain
from app.config import Settings
from app.market.hub import MarketHub
from app.models import BinoDexOrder, BrokerAccount, Trade, TradeSession, User
from app.services import users
from app.services.broker_accounts import BrokerAccountService
from app.services.engine import EngineError, TradeEngine
from tests.binodex_fake import CLIENT_ID, CLIENT_SECRET, FakeBinoDex

API = "https://api.binodex.test/v1"
OTC = 364060136           # GBP/USD OTC, payout 96, min 5s
SLOW = 111                # OTC pair with min_timeframe 15


class Clock:
    def __init__(self, t: float = 1793716400.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


class Rig:
    def __init__(self, fake, accounts, catalog, feed, broker, settings, clock):
        self.fake, self.accounts, self.catalog, self.feed = fake, accounts, catalog, feed
        self.broker, self.settings, self.clock = broker, settings, clock

    def engine(self) -> TradeEngine:
        hub = MarketHub()
        router = BrokerRouter(DemoBroker(hub, 15))
        router.register(self.broker)
        return TradeEngine(hub, router.default, self.settings, router)

    async def link(self, uid: int, email: str | None = None) -> None:
        email = email or f"user{uid}@example.com"
        self.fake.users.setdefault(email, 500 + uid)
        await users.upsert_user(uid, username=f"u{uid}", first_name="U")
        await users.complete_onboarding(uid, self.settings)
        await self.accounts.send_code(email)
        await self.accounts.link(uid, email, self.fake.codes[email])

    def bdx_uid(self, uid: int) -> int:
        return 500 + uid


@pytest.fixture
async def rig(tmp_path, monkeypatch):
    clock = Clock()
    monkeypatch.setattr(mkt.time, "time", clock)
    fake = FakeBinoDex()
    fake.clock = clock
    settings = Settings(database_url=f"sqlite+aiosqlite:///{tmp_path}/t.db", market_provider="simulated",
                        bot_token="x", binodex_expiry_sec=15, min_payout=85)
    await db.init_db(settings.database_url, "simulated")
    client = BinoDexClient(CLIENT_ID, CLIENT_SECRET, API, transport=fake.transport())
    accounts = BrokerAccountService(client, TokenCipher(Fernet.generate_key().decode()))
    catalog = OtcCatalog(client, 15, 85, 60)
    await catalog.refresh()
    monkeypatch.setattr(OtcCatalog, "fresh", property(lambda self: True))     # fake clock jumps minutes
    feed = BinoDexFeed(client, catalog, MarketHub(), watchlist_size=6)
    feed._now = clock
    await feed.sync_watchlist()

    async def fast_sleep(d):
        clock.t += d
        await asyncio.sleep(0)

    broker = BinoDexBroker(accounts, catalog, feed, CLIENT_ID, stale_sec=10 ** 7, settle_timeout=60,
                           sleep=fast_sleep, clock=clock)
    yield Rig(fake, accounts, catalog, feed, broker, settings, clock)
    await db.close_db()


def posts(fake) -> list[dict]:
    return [c[2] for c in fake.calls if c[0] == "POST" and c[1] == "/broker/user/trades"]


async def orders():
    async with db.session_scope() as s:
        return (await s.execute(select(BinoDexOrder).order_by(BinoDexOrder.id))).scalars().all()


# ====================================================================== broker: open / settle
async def test_open_sends_demo_only_and_settles_from_history(rig):
    await rig.link(1)
    opened = await rig.broker.open_trade(1, "GBP/USD", hub_key(OTC), "buy", 1000, 15, session_id=None)
    body = posts(rig.fake)[-1]
    assert body == {"asset_id": OTC, "amount": 10.0, "action": "up", "duration": 15, "is_demo": True}
    assert opened.ref == "9001" and opened.payout == 96 and opened.expiry_ts - opened.open_ts == 15
    (o,) = await orders()
    assert o.status == "confirmed" and o.broker_trade_id == 9001 and o.is_demo
    rig.fake.outcomes[rig.bdx_uid(1)] = ["win"]
    st = await rig.broker.settle(hub_key(OTC), opened, "buy")
    assert (st.result, st.profit_cents, st.payout) == ("win", 960, 96)


@pytest.mark.parametrize("outcome,result,cents", [("win", "win", 960), ("loss", "loss", -1000), ("refund", "refund", 0)])
async def test_result_mapping(rig, outcome, result, cents):
    await rig.link(1)
    rig.fake.outcomes[rig.bdx_uid(1)] = [outcome]
    opened = await rig.broker.open_trade(1, "GBP/USD", hub_key(OTC), "sell", 1000, 15)
    st = await rig.broker.settle(hub_key(OTC), opened, "sell")
    assert (st.result, st.profit_cents) == (result, cents)


def test_timestamps_in_ms_and_seconds():
    row = {"id": 1, "asset_id": 2, "action": "up", "amount": 5, "payout": 90, "open_price": 1.0,
           "open_timestamp": 1793716400123, "close_timestamp": 1793716410, "profit": 4.5, "close_price": 1.1}
    t = BrokerTrade.parse(row)
    assert abs(t.open_ts - 1793716400.123) < 1e-6 and t.close_ts == 1793716410
    assert settled_from(t).result == "win" and settled_from(t).profit_cents == 450


async def test_preflight_checks(rig):
    await rig.link(1)
    with pytest.raises(BrokerFatal) as e:                       # below BinoDex min_trade_amount
        rig.fake.min_trade_amount = 5
        await rig.broker.open_trade(1, "GBP/USD", hub_key(OTC), "buy", 400, 15)
    assert e.value.reason == "bdx_min_amount"
    rig.fake.min_trade_amount = 1
    rig.fake.demo_balance[rig.bdx_uid(1)] = 5.0
    with pytest.raises(BrokerFatal) as e:                       # BinoDex demo balance, not Kairo's
        await rig.broker.open_trade(1, "GBP/USD", hub_key(OTC), "buy", 1000, 15)
    assert e.value.reason == "no_balance"
    rig.fake.demo_balance[rig.bdx_uid(1)] = 10000.0
    with pytest.raises(BrokerError):                            # 10s not allowed on this pair
        await rig.broker.open_trade(1, "SLOW/OTC", hub_key(SLOW), "buy", 1000, 15)
    with pytest.raises(BrokerError):                            # market twin is not in the OTC catalog
        await rig.broker.open_trade(1, "EUR/USD", hub_key(24580260), "buy", 1000, 15)
    rig.broker.stale_sec = 1
    rig.clock.t += 120
    with pytest.raises(BrokerError):                            # quotes are stale
        await rig.broker.open_trade(1, "GBP/USD", hub_key(OTC), "buy", 1000, 15)
    assert posts(rig.fake) == []                                # nothing reached BinoDex


async def test_cannot_trade_and_not_linked(rig):
    rig.fake.can_trade = False
    await rig.link(1)
    with pytest.raises(BrokerFatal) as e:
        await rig.broker.open_trade(1, "GBP/USD", hub_key(OTC), "buy", 1000, 15)
    assert e.value.reason == "bdx_cannot_trade"
    await users.upsert_user(2, username="x", first_name="X")
    with pytest.raises(BrokerFatal) as e:
        await rig.broker.open_trade(2, "GBP/USD", hub_key(OTC), "buy", 1000, 15)
    assert e.value.reason == "bdx_not_linked"
    assert posts(rig.fake) == []


# ====================================================================== duplicates / lost answers
async def test_lost_response_after_creation_is_found_not_resent(rig):
    await rig.link(1)
    rig.fake.lose_response = ["after_create"]
    opened = await rig.broker.open_trade(1, "GBP/USD", hub_key(OTC), "buy", 1000, 15)
    assert len(posts(rig.fake)) == 1 and len(rig.fake.trades) == 1
    assert opened.ref == "9001"
    (o,) = await orders()
    assert o.status == "confirmed"


async def test_lost_request_proven_absent_then_retry_is_safe(rig):
    await rig.link(1)
    rig.fake.lose_response = ["before_create"]
    with pytest.raises(BrokerError) as e:
        await rig.broker.open_trade(1, "GBP/USD", hub_key(OTC), "buy", 1000, 15)
    assert not isinstance(e.value, BrokerFatal)
    assert (await orders())[0].status == "failed" and rig.fake.trades == {}
    await rig.broker.open_trade(1, "GBP/USD", hub_key(OTC), "buy", 1000, 15)
    assert len(rig.fake.trades) == 1


async def test_unverifiable_order_blocks_new_trades(rig):
    await rig.link(1)
    rig.fake.lose_response = ["after_create"]
    rig.fake.trade_history_fail = httpx.ConnectError("down")
    with pytest.raises(BrokerUncertain):
        await rig.broker.open_trade(1, "GBP/USD", hub_key(OTC), "buy", 1000, 15)
    assert (await orders())[0].status == "unknown"
    with pytest.raises(BrokerUncertain):                        # still unknown: nothing new is sent
        await rig.broker.open_trade(1, "GBP/USD", hub_key(OTC), "buy", 1000, 15)
    assert len(posts(rig.fake)) == 1
    rig.fake.trade_history_fail = None                          # history back: the hidden trade surfaces
    with pytest.raises(BrokerUncertain) as e:
        await rig.broker.open_trade(1, "GBP/USD", hub_key(OTC), "buy", 1000, 15)
    assert "9001" in e.value.message and len(posts(rig.fake)) == 1
    assert (await orders())[0].status == "confirmed"


async def test_reconcile_ignores_other_trades(rig):
    await rig.link(1)
    rig.fake.source = "platform"                                # trades the user opened by hand on BinoDex
    rig.fake.lose_response = ["after_create"]
    with pytest.raises(BrokerError):
        await rig.broker.open_trade(1, "GBP/USD", hub_key(OTC), "buy", 1000, 15)
    assert (await orders())[0].status == "failed"


async def test_auth_failure_retried_once_with_refresh(rig):
    await rig.link(1)
    real_open = rig.fake.open_trade
    calls = {"n": 0}

    def flaky(uid, body):
        calls["n"] += 1
        if calls["n"] == 1:
            return rig.fake._err(401, "Authentication failed: Invalid token")
        return real_open(uid, body)
    rig.fake.open_trade = flaky
    opened = await rig.broker.open_trade(1, "GBP/USD", hub_key(OTC), "buy", 1000, 15)
    assert opened.ref and len(rig.fake.trades) == 1 and rig.fake.count("/broker/user-auth/refresh") == 1


async def test_rejections_become_fatal(rig):
    await rig.link(1)
    rig.fake.reject_next = [(400, "Market is busy"), (400, "Market is busy"), (400, "Market is busy")]
    for _ in range(2):
        with pytest.raises(BrokerError) as e:
            await rig.broker.open_trade(1, "GBP/USD", hub_key(OTC), "buy", 1000, 15)
        assert not isinstance(e.value, BrokerFatal)
    with pytest.raises(BrokerFatal):
        await rig.broker.open_trade(1, "GBP/USD", hub_key(OTC), "buy", 1000, 15)
    rig.fake.reject_next = [(400, "Insufficient balance")]
    with pytest.raises(BrokerFatal):
        await rig.broker.open_trade(1, "GBP/USD", hub_key(OTC), "buy", 1000, 15)


async def test_settle_timeout_is_uncertain(rig):
    await rig.link(1)
    opened = await rig.broker.open_trade(1, "GBP/USD", hub_key(OTC), "buy", 1000, 15)
    rig.fake.trade_history_fail = httpx.Response(503, text="down")
    with pytest.raises(BrokerUncertain):
        await rig.broker.settle(hub_key(OTC), opened, "buy")


# ====================================================================== REAL trading is blocked
def test_client_never_picks_the_account_by_default():
    # The demo helper cannot be switched to real; the generic call has no default account.
    assert "is_demo" not in inspect.signature(BinoDexClient.open_demo_trade).parameters
    p = inspect.signature(BinoDexClient.open_trade).parameters["is_demo"]
    assert p.kind is inspect.Parameter.KEYWORD_ONLY and p.default is inspect.Parameter.empty
    p = inspect.signature(BinoDexClient.list_trades).parameters["is_demo"]
    assert p.kind is inspect.Parameter.KEYWORD_ONLY and p.default is inspect.Parameter.empty


async def test_real_trade_in_response_disables_broker(rig):
    await rig.link(1)
    rig.fake.report_real = True
    with pytest.raises(BrokerFatal) as e:
        await rig.broker.open_trade(1, "GBP/USD", hub_key(OTC), "buy", 1000, 15)
    assert e.value.reason == "broker_disabled" and rig.broker.disabled
    rig.fake.report_real = False
    with pytest.raises(BrokerFatal):
        await rig.broker.open_trade(1, "GBP/USD", hub_key(OTC), "buy", 1000, 15)
    assert len(posts(rig.fake)) == 1
    assert all(p["is_demo"] is True for p in posts(rig.fake))


def test_real_mode_refused_at_startup(tmp_path):
    from app.main import make_binodex_accounts
    with pytest.raises(RuntimeError):
        make_binodex_accounts(Settings(database_url=f"sqlite+aiosqlite:///{tmp_path}/r.db", bot_token="x",
                                       binodex_client_id="c", binodex_client_secret="s",
                                       binodex_token_key=Fernet.generate_key().decode(), binodex_mode="real"))


# ====================================================================== engine integration
async def run(engine, uid, strategy="NOVA", knees=3, amount=10, account="binodex", timeout=20):
    done = asyncio.Event()

    async def on_end(_sid):
        done.set()
    engine.on_session_end = on_end
    sess = await engine.prepare(uid, amount, strategy, knees, 2.3, venue=account)
    await engine.start(sess.id, uid)
    await asyncio.wait_for(done.wait(), timeout)
    return sess.id


async def session_and_trades(sid):
    async with db.session_scope() as s:
        sess = await s.get(TradeSession, sid)
        trades = (await s.execute(select(Trade).where(Trade.session_id == sid).order_by(Trade.id))).scalars().all()
        return sess, trades


async def test_engine_martingale_on_binodex_demo(rig):
    await rig.link(1)
    rig.fake.outcomes[rig.bdx_uid(1)] = ["loss", "win", "refund", "win"]
    async with db.session_scope() as s:
        kairo_demo_before = (await s.get(User, 1)).demo_balance_cents
    engine = rig.engine()
    sid = await run(engine, 1)
    sess, trades = await session_and_trades(sid)
    assert sess.status == "finished" and sess.mode == "bdx_demo"
    assert [t.result for t in trades] == ["loss", "win", "refund", "win"]
    assert [t.stake_cents for t in trades] == [1000, 2300, 1000, 1000]
    assert [t.pnl_cents for t in trades] == [-1000, 2208, 0, 960]          # BinoDex profit, payout 96%
    assert sess.pnl_cents == 2168
    assert all(t.mode == "bdx_demo" and t.broker_ref for t in trades)
    async with db.session_scope() as s:
        u = await s.get(User, 1)
    assert u.demo_balance_cents == kairo_demo_before                       # balances are not mixed
    assert sess.tokens_used == 3 and u.tokens == 60 - 3
    assert all(p["is_demo"] is True and p["duration"] == 15 for p in posts(rig.fake))


async def test_engine_prepare_checks(rig):
    engine = rig.engine()
    await users.upsert_user(5, username="n", first_name="N")
    await users.complete_onboarding(5, rig.settings)
    with pytest.raises(EngineError) as e:
        await engine.prepare(5, 10, "FOCUS", 1, 2.3, venue="binodex")
    assert e.value.code == "bdx_not_linked"
    await rig.link(1)
    rig.fake.demo_balance[rig.bdx_uid(1)] = 3.0
    with pytest.raises(EngineError) as e:
        await engine.prepare(1, 10, "FOCUS", 1, 2.3, venue="binodex")
    assert e.value.code == "no_balance"
    with pytest.raises(EngineError) as e:
        await engine.prepare(1, 10, "FOCUS", 1, 2.3, venue="real")
    assert e.value.code == "bad_venue"


async def test_demo_engine_path_still_uses_demo_broker(rig):
    engine = rig.engine()
    assert engine.router.get("demo") is None and engine.router.get("bdx_demo") is rig.broker


async def test_knee_limit_and_fatal_stop(rig):
    await rig.link(1)
    rig.fake.outcomes[rig.bdx_uid(1)] = ["loss", "loss"]
    sid = await run(rig.engine(), 1, strategy="FOCUS", knees=2)
    sess, trades = await session_and_trades(sid)
    assert sess.stop_reason == "knee_limit" and [t.stake_cents for t in trades] == [1000, 2300]
    rig.fake.reject_next = [(400, "Insufficient balance")]
    sid = await run(rig.engine(), 1, strategy="FOCUS", knees=2)
    sess, trades = await session_and_trades(sid)
    assert sess.stop_reason == "broker_rejected" and trades == []


async def test_unconfirmed_open_stops_session_without_resend(rig):
    await rig.link(1)
    rig.fake.lose_response = ["after_create"]
    rig.fake.trade_history_fail = httpx.ConnectError("down")
    sid = await run(rig.engine(), 1, strategy="FOCUS", knees=1)
    sess, trades = await session_and_trades(sid)
    assert sess.stop_reason == "broker_uncertain" and trades == [] and len(posts(rig.fake)) == 1


# ====================================================================== restart recovery
async def _crash_after_open(rig, uid, attach_trade_row: bool):
    """A session in 'running' state whose trade was confirmed by BinoDex right before a crash."""
    engine = rig.engine()
    sess = await engine.prepare(uid, 10, "NOVA", 2, 2.3, venue="binodex")
    async with db.session_scope() as s:
        row = await s.get(TradeSession, sess.id)
        row.status = "running"
    opened = await rig.broker.open_trade(uid, "GBP/USD", hub_key(OTC), "buy", 1000, 15, session_id=sess.id,
                                         trade_no=1, step=1)
    if attach_trade_row:
        from datetime import datetime, timezone
        async with db.session_scope() as s:
            s.add(Trade(session_id=sess.id, user_id=uid, mode="bdx_demo", trade_no=1, step=1, symbol="GBP/USD",
                        direction="buy", stake_cents=1000, payout=96, open_price=opened.open_price,
                        opened_at=datetime.fromtimestamp(opened.open_ts, timezone.utc),
                        expires_at=datetime.fromtimestamp(opened.expiry_ts, timezone.utc), broker_ref=opened.ref))
            (await s.get(TradeSession, sess.id)).steps_done = 1
    return sess.id


@pytest.mark.parametrize("attached", [True, False])
async def test_restart_settles_open_trade_from_history(rig, attached):
    await rig.link(1)
    rig.fake.outcomes[rig.bdx_uid(1)] = ["loss", "win", "win"]
    sid = await _crash_after_open(rig, 1, attach_trade_row=attached)
    engine = rig.engine()                                     # "new process"
    done = asyncio.Event()

    async def on_end(_):
        done.set()
    engine.on_session_end = on_end
    await engine.resume_all()
    await asyncio.wait_for(done.wait(), 20)
    sess, trades = await session_and_trades(sid)
    assert sess.status == "finished"
    assert [(t.result, t.stake_cents) for t in trades] == [("loss", 1000), ("win", 2300), ("win", 1000)]
    assert trades[0].broker_ref == "9001"                     # the pre-crash trade, not refunded, not duplicated
    assert len(posts(rig.fake)) == 3
    assert any(e["type"] == "recovered" for e in sess.events)


async def test_restart_with_unverifiable_order_stops_then_reconciles(rig):
    await rig.link(1)
    engine = rig.engine()
    sess = await engine.prepare(1, 10, "FOCUS", 1, 2.3, venue="binodex")
    async with db.session_scope() as s:
        (await s.get(TradeSession, sess.id)).status = "running"
    rig.fake.lose_response = ["after_create"]
    rig.fake.trade_history_fail = httpx.ConnectError("down")
    with pytest.raises(BrokerUncertain):
        await rig.broker.open_trade(1, "GBP/USD", hub_key(OTC), "buy", 1000, 15, session_id=sess.id,
                                    trade_no=1, step=1)
    engine2 = rig.engine()
    done = asyncio.Event()

    async def on_end(_):
        done.set()
    engine2.on_session_end = on_end
    await engine2.resume_all()
    await asyncio.wait_for(done.wait(), 10)
    stopped, trades = await session_and_trades(sess.id)
    assert stopped.stop_reason == "broker_uncertain" and trades == [] and len(posts(rig.fake)) == 1
    # Later BinoDex is reachable again: the hidden trade is attached and settled, never re-sent.
    rig.fake.trade_history_fail = None
    rig.fake.outcomes[rig.bdx_uid(1)] = ["win"]
    rig.clock.t += 30
    assert await rig.broker.orphan_orders(sess.id)
    sid = sess.id
    await engine2._venue_recover(sid, rig.broker)
    _, trades = await session_and_trades(sid)
    assert [(t.result, t.broker_ref) for t in trades] == [("win", "9001")] and len(posts(rig.fake)) == 1


async def test_background_reconcile_for_stopped_sessions(rig):
    await rig.link(1)
    rig.fake.outcomes[rig.bdx_uid(1)] = ["win"]
    engine = rig.engine()
    sid = await _crash_after_open(rig, 1, attach_trade_row=True)
    async with db.session_scope() as s:
        row = await s.get(TradeSession, sid)
        row.status, row.stop_reason = "stopped", "broker_uncertain"
    assert await engine.reconcile_stopped() == 0              # not expired yet
    rig.clock.t += 20
    assert await engine.reconcile_stopped() == 1
    _, trades = await session_and_trades(sid)
    assert trades[0].result == "win" and trades[0].pnl_cents == 960


async def test_demo_trades_are_still_refunded_on_restart_but_binodex_are_not(rig):
    await rig.link(1)
    sid = await _crash_after_open(rig, 1, attach_trade_row=True)
    from datetime import datetime, timezone
    async with db.session_scope() as s:
        s.add(Trade(session_id=sid, user_id=1, mode="demo", trade_no=9, step=1, symbol="X", direction="buy",
                    stake_cents=100, payout=90, open_price=1.0, opened_at=datetime.now(timezone.utc),
                    expires_at=datetime.now(timezone.utc), broker_ref="demo-x"))
        (await s.get(TradeSession, sid)).status = "stopped"   # keep the session from resuming here
    await rig.engine().resume_all()
    async with db.session_scope() as s:
        rows = {t.mode: t.result for t in (await s.execute(select(Trade))).scalars()}
    assert rows == {"demo": "refund", "bdx_demo": "pending"}


# ====================================================================== several users
async def test_several_users_trade_concurrently_on_their_own_accounts(rig):
    for uid in (1, 2, 3):
        await rig.link(uid)
        rig.fake.outcomes[rig.bdx_uid(uid)] = ["win"] * 3
    engine = rig.engine()
    done = {uid: asyncio.Event() for uid in (1, 2, 3)}
    sids = {}

    async def on_end(sid):
        for uid, s_ in sids.items():
            if s_ == sid:
                done[uid].set()
    engine.on_session_end = on_end
    for uid in (1, 2, 3):
        sess = await engine.prepare(uid, 10 + uid, "PRIME", 1, 2.3, venue="binodex")
        sids[uid] = sess.id
    await asyncio.gather(*(engine.start(sids[u], u) for u in (1, 2, 3)))
    await asyncio.wait_for(asyncio.gather(*(e.wait() for e in done.values())), 30)
    for uid in (1, 2, 3):
        sess, trades = await session_and_trades(sids[uid])
        assert sess.status == "finished" and len(trades) == 3
        assert all(t.user_id == uid and t.stake_cents == (10 + uid) * 100 for t in trades)
        owners = {rig.fake.trades[int(t.broker_ref)]["uid"] for t in trades}
        assert owners == {rig.bdx_uid(uid)}                   # every trade went to this user's account
    async with db.session_scope() as s:
        accs = (await s.execute(select(BrokerAccount))).scalars().all()
    assert len({a.external_user_id for a in accs}) == 3


async def test_trading_grant_missing_stops_session_once(rig):
    """Broker API: trading is a separate grant; until given, POST /user/trades answers 403 {field: trading}."""
    await rig.link(1)
    rig.fake.trading_enabled = False
    sid = await run(rig.engine(), 1, strategy="FOCUS", knees=1)
    sess, trades = await session_and_trades(sid)
    assert sess.stop_reason == "bdx_trading_disabled" and trades == []
    assert len(posts(rig.fake)) == 1 and rig.fake.count("/broker/user-auth/refresh") == 0   # no token refresh on 403


async def test_session_starts_even_before_background_quotes(rig):
    """prepare() loads BinoDex quotes itself when nothing is fresh yet, instead of failing with "no pairs"."""
    await rig.link(1)
    rig.feed._seen.clear()                                          # as right after start / after a 429 pause
    sess = await rig.engine().prepare(1, 10, "FOCUS", 1, 2.3, venue="binodex")
    assert sess.cur_symbol and sess.signal["payout"] >= 85


# ====================================================================== REAL account (BINODEX_REAL_TRADING)
from app.brokers.binodex.real_guard import RealGuard, series_stakes  # noqa: E402


def real_rig(rig, **cfg):
    """A real-account broker next to the demo one, sharing catalog and feed (as in app/main.py)."""
    s = rig.settings.model_copy(update={"binodex_client_id": CLIENT_ID, "binodex_client_secret": "x",
                                        "binodex_real_trading": True, "binodex_real_max_stake": 50.0,
                                        "binodex_real_daily_loss": 100.0, **cfg})
    rig.settings = s
    from datetime import datetime, timezone
    guard = RealGuard(s, clock=lambda: datetime.fromtimestamp(rig.clock(), timezone.utc))   # trades use the fake clock
    real = BinoDexBroker(rig.accounts, rig.catalog, rig.feed, CLIENT_ID, stale_sec=10 ** 7, settle_timeout=60,
                         sleep=rig.broker._sleep, clock=rig.clock, is_demo=False, guard=guard)
    return real, guard


def real_engine(rig, real) -> TradeEngine:
    hub = MarketHub()
    router = BrokerRouter(DemoBroker(hub, 15))
    router.register(rig.broker)
    router.register(real)
    return TradeEngine(hub, router.default, rig.settings, router)


def test_real_broker_needs_a_guard(rig):
    with pytest.raises(ValueError):
        BinoDexBroker(rig.accounts, rig.catalog, rig.feed, CLIENT_ID, 10, is_demo=False)
    assert rig.broker.mode == "bdx_demo" and rig.broker.is_demo is True


async def test_real_needs_switch_and_user_acceptance(rig):
    real, guard = real_rig(rig, binodex_real_trading=False)
    await rig.link(1)
    rig.fake.real_balance[rig.bdx_uid(1)] = 200.0
    assert (await real.check_user(1))[0] == "real_disabled"
    real, guard = real_rig(rig)
    assert (await real.check_user(1))[0] == "real_not_accepted"
    with pytest.raises(BrokerFatal) as e:
        await real.open_trade(1, "GBP/USD", hub_key(OTC), "buy", 1000, 15)
    assert e.value.reason == "real_not_accepted" and not posts(rig.fake)
    await guard.accept(1)
    assert await real.check_user(1) is None
    await guard.revoke(1)
    assert (await real.check_user(1))[0] == "real_not_accepted"


async def test_real_trade_sends_is_demo_false_and_uses_real_balance(rig):
    real, guard = real_rig(rig)
    await rig.link(1)
    await guard.accept(1)
    rig.fake.real_balance[rig.bdx_uid(1)] = 200.0
    assert await real.balance_cents(1) == 20000
    opened = await real.open_trade(1, "GBP/USD", hub_key(OTC), "buy", 1000, 15)
    assert posts(rig.fake)[-1]["is_demo"] is False
    (o,) = await orders()
    assert o.is_demo is False and o.status == "confirmed"
    rig.fake.outcomes[rig.bdx_uid(1)] = ["win"]
    st = await real.settle(hub_key(OTC), opened, "buy")
    assert st.result == "win" and st.profit_cents == 960
    assert rig.fake.real_balance[rig.bdx_uid(1)] == pytest.approx(209.6)
    assert rig.fake.demo_balance.get(rig.bdx_uid(1), 10000.0) == 10000.0        # demo untouched


async def test_real_insufficient_balance(rig):
    real, guard = real_rig(rig)
    await rig.link(1)
    await guard.accept(1)
    with pytest.raises(BrokerFatal) as e:                                       # real balance is 0
        await real.open_trade(1, "GBP/USD", hub_key(OTC), "buy", 1000, 15)
    assert e.value.reason == "no_balance" and "реальном" in e.value.message


async def test_account_mismatch_disables_only_that_broker(rig):
    real, guard = real_rig(rig)
    await rig.link(1)
    await guard.accept(1)
    rig.fake.real_balance[rig.bdx_uid(1)] = 200.0
    rig.fake.report_flip = True
    with pytest.raises(BrokerFatal) as e:
        await real.open_trade(1, "GBP/USD", hub_key(OTC), "buy", 1000, 15)
    assert e.value.reason == "broker_disabled" and real.disabled == "account_mismatch"
    assert rig.broker.disabled is None


async def test_demo_and_real_orders_never_mix(rig):
    real, guard = real_rig(rig)
    await rig.link(1)
    await guard.accept(1)
    rig.fake.real_balance[rig.bdx_uid(1)] = 200.0
    rig.fake.lose_response = ["after_create"]
    rig.fake.trade_history_fail = httpx.Response(503)
    with pytest.raises(BrokerUncertain):
        await real.open_trade(1, "GBP/USD", hub_key(OTC), "buy", 1000, 15)
    # the stuck REAL order is not the demo broker's business, and the other way round
    assert await rig.broker.unresolved_orders(1) == []
    assert len(await real.unresolved_orders(1)) == 1
    rig.fake.trade_history_fail = None
    (oid,) = await real.unresolved_orders(1)
    assert (await real.resolve_order(oid)).status == "confirmed"


def test_series_stakes():
    assert series_stakes(1000, 3, 2.3) == [1000, 2300, 5290]


async def test_real_limits_checked_before_the_series_and_each_trade(rig):
    real, guard = real_rig(rig, binodex_real_max_stake=25.0, binodex_real_daily_loss=40.0)
    await rig.link(1)
    await guard.accept(1)
    rig.fake.real_balance[rig.bdx_uid(1)] = 500.0
    assert (await real.check_session(1, 1000, 3, 2.3))[0] == "real_stake_limit"       # 3rd knee $52.90 > $25
    assert (await real.check_session(1, 2000, 2, 2.3))[0] == "real_stake_limit"       # 2nd knee $46 > $25
    assert (await real.check_session(1, 1500, 2, 2.15))[0] == "real_stake_limit"      # $32.25 > $25
    assert await real.check_session(1, 1000, 2, 2.3) is None                          # 10 + 23 = 33 <= 40
    assert (await guard.check_trade(1, 2600))[0] == "real_stake_limit"
    # a realised loss today counts against the daily limit
    rig.fake.outcomes[rig.bdx_uid(1)] = ["loss", "loss"]
    engine = real_engine(rig, real)
    sid = await run(engine, 1, strategy="FOCUS", knees=2, amount=10, account="binodex_real")
    sess, trades = await session_and_trades(sid)
    assert sess.mode == "bdx_real" and [t.result for t in trades] == ["loss", "loss"]
    assert [t.stake_cents for t in trades] == [1000, 2300]
    assert await guard.loss_today_cents(1) == 3300
    assert all(p["is_demo"] is False for p in posts(rig.fake))
    with pytest.raises(EngineError) as e:                                             # $7 left < $10
        await engine.prepare(1, 10, "FOCUS", 1, 2.3, venue="binodex_real")
    assert e.value.code == "real_daily_limit"
    assert (await guard.check_trade(1, 800))[0] == "real_daily_limit"


async def test_real_session_on_engine_keeps_demo_balance(rig):
    real, guard = real_rig(rig)
    await rig.link(1)
    await guard.accept(1)
    rig.fake.real_balance[rig.bdx_uid(1)] = 100.0
    rig.fake.outcomes[rig.bdx_uid(1)] = ["win"]
    engine = real_engine(rig, real)
    sid = await run(engine, 1, strategy="FOCUS", knees=1, amount=5, account="binodex_real")
    sess, trades = await session_and_trades(sid)
    assert sess.status == "finished" and trades[0].mode == "bdx_real" and trades[0].pnl_cents == 480
    assert rig.fake.real_balance[rig.bdx_uid(1)] == pytest.approx(104.8)
    assert rig.fake.demo_balance.get(rig.bdx_uid(1), 10000.0) == 10000.0


async def test_real_allowlist_limits_who_may_trade_real(rig):
    real, guard = real_rig(rig, binodex_real_users="777, 1")
    await rig.link(1)
    await rig.link(2)
    await guard.accept(1)
    await guard.accept(2)
    assert await real.check_user(1) is None
    assert (await real.check_user(2))[0] == "real_not_allowed"
    assert rig.settings.accounts_for(2) == [a for a in rig.settings.accounts if a != "binodex_real"]
    assert "binodex_real" in rig.settings.accounts_for(1)


async def test_real_has_no_limits_until_the_user_sets_one(rig):
    real, guard = real_rig(rig, binodex_real_max_stake=0.0, binodex_real_daily_loss=0.0)
    await rig.link(1)
    await guard.accept(1)
    assert await guard.limits(1) == {"max_stake": None, "daily_loss": None, "user_daily_loss": None, "owner_daily_loss": None}
    assert await real.check_session(1, 50000, 5, 3.0) is None                        # no caps imposed by us
    await guard.set_user_loss_limit(1, 30)
    assert (await guard.limits(1))["daily_loss"] == 30.0
    assert (await real.check_session(1, 1000, 2, 2.3))[0] == "real_daily_limit"       # 10 + 23 > 30
    assert await real.check_session(1, 1000, 1, 2.3) is None
    await guard.set_user_loss_limit(1, None)                                          # removed on request
    assert (await guard.limits(1))["daily_loss"] is None


async def test_stricter_of_user_limit_and_owner_cap_applies(rig):
    real, guard = real_rig(rig, binodex_real_max_stake=0.0, binodex_real_daily_loss=40.0)
    await rig.link(1)
    await guard.set_user_loss_limit(1, 100)
    assert (await guard.limits(1))["daily_loss"] == 40.0
    await guard.set_user_loss_limit(1, 20)
    assert (await guard.limits(1))["daily_loss"] == 20.0
