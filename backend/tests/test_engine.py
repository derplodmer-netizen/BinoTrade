"""Trading Engine safety rules (MockBrokerAdapter + in-memory store, virtual time)."""
from __future__ import annotations

from decimal import Decimal

from app.brokers.base import BrokerUncertain, Settled
from app.brokers.mock import MockBrokerAdapter
from app.trading.engine import TradingEngine
from app.trading.memory_store import MemoryTradingStore
from app.trading.ports import OrderRow

from .helpers import Env, FakeClock, FixedScanner, minutes, rules_from, run, session_kwargs


class ScriptedMock(MockBrokerAdapter):
    """Mock with forced outcomes: list of 'win' | 'loss' | 'refund'."""

    def __init__(self, clock: FakeClock, outcomes=None, **kw):
        super().__init__(clock=clock.time, sleep=clock.sleep, **kw)
        self.outcomes = list(outcomes or [])
        self.opens = 0

    async def open(self, req):
        self.opens += 1
        return await super().open(req)

    def _result(self, t):
        if not self.outcomes:
            return super()._result(t)
        r = self.outcomes.pop(0)
        pnl = {"win": (t["stake"] * Decimal(t["payout"]) / 100).quantize(Decimal("0.01")),
               "loss": -t["stake"], "refund": Decimal("0")}[r]
        return Settled(result=r, close_price=t["open_price"], pnl=pnl, payout=t["payout"])


def build(outcomes=None, env: Env | None = None, overrides=None, account="mock"):
    clock = FakeClock()
    store = MemoryTradingStore()
    adapter = ScriptedMock(clock, outcomes)
    if account != "mock":
        adapter.account, adapter.name = account, f"bdx_{account}"

    async def real_allowed(uid):
        return False
    eng = TradingEngine(store, {adapter.account: adapter}, rules_from(env, overrides), real_allowed,
                        clock=clock.now, sleep=clock.sleep, scan_interval=5)
    eng.sessions.scanner = FixedScanner()
    return clock, store, adapter, eng


def start(store, clock, **kw):
    s = store.add_session(**session_kwargs(**kw))
    s.started_at = clock.now()
    s.ends_at = clock.now() + minutes(30)
    return s


def test_session_completes_after_max_trades():
    clock, store, adapter, eng = build(["win", "loss", "win"])
    s = start(store, clock, max_trades=3)
    run(eng._run(s.id))
    st = store.sessions[s.id]
    assert st.status == "finished" and st.stop_reason == "completed"
    assert (st.trades_done, st.wins, st.losses) == (3, 2, 1)
    assert adapter.opens == 3
    assert st.pnl == Decimal("9.20") + Decimal("9.20") - Decimal("10")


def test_fixed_stake_no_martingale_after_loss():
    clock, store, adapter, eng = build(["loss", "loss", "win"])
    s = start(store, clock, max_trades=3)
    run(eng._run(s.id))
    assert {o.stake for o in store.orders.values()} == {Decimal("10")}


def test_stops_at_session_loss_limit():
    clock, store, adapter, eng = build(["loss"] * 10)
    s = start(store, clock, max_trades=10, max_session_loss=Decimal("25"), budget=Decimal("100"))
    run(eng._run(s.id))
    st = store.sessions[s.id]
    assert st.stop_reason == "session_loss"
    assert st.losses == 2          # 2 x $10 lost; a third $10 would exceed $25
    assert adapter.opens == 2


def test_daily_loss_limit_counts_confirmed_losses_only():
    clock, store, adapter, eng = build(["loss"] * 10, overrides={"max_daily_loss": "15"})
    s = start(store, clock, max_trades=10, max_session_loss=Decimal("15"), budget=Decimal("15"))
    run(eng._run(s.id))
    assert store.sessions[s.id].stop_reason in ("daily_loss", "session_loss")
    assert adapter.opens == 1


def test_global_kill_switch_stops_before_any_order():
    clock, store, adapter, eng = build(overrides={"global_kill_switch": True})
    s = start(store, clock)
    run(eng._run(s.id))
    assert store.sessions[s.id].stop_reason == "global_kill_switch"
    assert adapter.opens == 0 and not store.orders


def test_user_kill_switch_stops():
    clock, store, adapter, eng = build()
    store.flags[7] = (False, True)
    s = start(store, clock)
    run(eng._run(s.id))
    assert store.sessions[s.id].stop_reason == "user_kill_switch"
    assert adapter.opens == 0


def test_blocked_user_cannot_trade():
    clock, store, adapter, eng = build()
    store.flags[7] = (True, False)
    s = start(store, clock)
    run(eng._run(s.id))
    assert store.sessions[s.id].stop_reason == "user_blocked"


def test_auto_trading_switched_off_by_admin():
    clock, store, adapter, eng = build(overrides={"auto_trading_enabled": False})
    s = start(store, clock)
    run(eng._run(s.id))
    assert store.sessions[s.id].stop_reason == "feature_disabled"


def test_stop_request_finishes_with_user_reason():
    clock, store, adapter, eng = build(["win"] * 5)
    s = start(store, clock, max_trades=5)
    store.sessions[s.id].status = "stopping"
    run(eng._run(s.id))
    assert store.sessions[s.id].stop_reason == "user" and adapter.opens == 0


def test_session_time_limit():
    clock, store, adapter, eng = build(["win"] * 50)
    s = start(store, clock, max_trades=50)
    store.sessions[s.id].ends_at = clock.now() + minutes(3)
    run(eng._run(s.id))
    st = store.sessions[s.id]
    assert st.stop_reason == "session_time"
    assert st.trades_done < 50


def test_stake_above_admin_limit_is_refused():
    clock, store, adapter, eng = build(overrides={"max_stake": "5"})
    s = start(store, clock)
    run(eng._run(s.id))
    assert store.sessions[s.id].stop_reason == "stake_too_large"
    assert adapter.opens == 0


def test_stake_above_balance_share_is_refused():
    clock, store, adapter, eng = build()
    adapter.balances[7] = Decimal("100")          # 5% of 100 = 5 < stake 10
    s = start(store, clock)
    run(eng._run(s.id))
    assert store.sessions[s.id].stop_reason == "balance_share"


def test_real_account_refused_when_real_disabled():
    clock, store, adapter, eng = build(account="real")
    s = start(store, clock, account="real", broker_mode="bdx_real")
    run(eng._run(s.id))
    assert store.sessions[s.id].stop_reason == "real_disabled"
    assert adapter.opens == 0


def test_unknown_account_mode_never_trades():
    clock, store, adapter, eng = build()
    s = start(store, clock, account="mock", broker_mode="something_else")
    run(eng._run(s.id))
    assert store.sessions[s.id].stop_reason == "unknown_account"
    assert adapter.opens == 0


def test_broker_offline_stops_session():
    clock, store, adapter, eng = build()
    adapter.connected = False
    s = start(store, clock)
    run(eng._run(s.id))
    assert store.sessions[s.id].stop_reason == "broker_unavailable"
    assert adapter.opens == 0


def test_lost_response_stops_and_is_never_resent():
    clock, store, adapter, eng = build()
    adapter.fail_next_open = ["uncertain"]
    s = start(store, clock, max_trades=3)
    run(eng._run(s.id))
    st = store.sessions[s.id]
    assert st.stop_reason == "broker_uncertain"
    assert adapter.opens == 1                          # exactly one request
    [order] = store.orders.values()
    assert order.status == "unknown"
    assert not store.trades

    # reconciliation later finds the trade by the same client order id and records it once
    run(eng.reconcile_round())
    run(eng.reconcile_round())
    assert store.orders[order.id].status == "confirmed"
    assert len(store.trades) == 1


def test_unresolved_previous_order_blocks_new_session():
    clock, store, adapter, eng = build()

    async def undecidable(user_id, client_order_id):
        raise BrokerUncertain("history unavailable")
    adapter.recover = undecidable
    run(store.create_order(OrderRow(id=0, client_order_id="old-1", user_id=7, session_id=None, signal_id=None,
                                    account="mock", broker_mode="mock", asset_id=900001, symbol="EUR/USD (MOCK)",
                                    is_otc=True, direction="up", stake=Decimal("10"), expiry_sec=60, status="unknown")))
    s = start(store, clock)
    run(eng._run(s.id))
    assert store.sessions[s.id].stop_reason == "unresolved_order"
    assert adapter.opens == 0


def test_order_proven_not_created_is_failed_and_trading_continues():
    clock, store, adapter, eng = build(["win"])
    run(store.create_order(OrderRow(id=0, client_order_id="old-2", user_id=7, session_id=None, signal_id=None,
                                    account="mock", broker_mode="mock", asset_id=900001, symbol="EUR/USD (MOCK)",
                                    is_otc=True, direction="up", stake=Decimal("10"), expiry_sec=60, status="sent")))
    run(eng.reconcile_round())
    assert [o.status for o in store.orders.values()] == ["failed"]
    s = start(store, clock, max_trades=1)
    run(eng._run(s.id))
    assert store.sessions[s.id].stop_reason == "completed"


def test_fatal_broker_refusal_stops_with_reason():
    clock, store, adapter, eng = build()
    adapter.fail_next_open = ["fatal"]
    s = start(store, clock)
    run(eng._run(s.id))
    assert store.sessions[s.id].stop_reason == "broker_rejected"


def test_three_temporary_failures_stop_the_session():
    clock, store, adapter, eng = build()
    adapter.fail_next_open = ["error", "error", "error"]
    s = start(store, clock)
    run(eng._run(s.id))
    assert store.sessions[s.id].stop_reason == "broker_unavailable"
    assert all(o.status == "failed" for o in store.orders.values())


def test_result_applied_once():
    clock, store, adapter, eng = build(["win"])
    s = start(store, clock, max_trades=1)
    run(eng._run(s.id))
    [t] = store.trades.values()
    again = run(store.apply_result(t.id, Settled("loss", 1.0, Decimal("-10"), 92)))
    assert again is False and store.trades[t.id].result == "win"
    assert store.sessions[s.id].trades_done == 1


def test_no_market_waits_instead_of_inventing():
    clock, store, adapter, eng = build(["win"])
    s = start(store, clock, min_payout=99)          # no mock asset pays 99 %
    store.sessions[s.id].ends_at = clock.now() + minutes(2)
    run(eng._run(s.id))
    assert store.sessions[s.id].stop_reason == "session_time"
    assert adapter.opens == 0


# ------------------------------------------------------------------ signal orders
def _queue_signal(store, clock, signal_id="sig-1", accepted=True, age_sec=0):
    from datetime import timedelta
    store.signals[signal_id] = {"status": "ACCEPTED" if accepted else "ACTIVE",
                                "expires_at": clock.now() + timedelta(seconds=10 - age_sec)}
    return run(store.create_order(OrderRow(id=0, client_order_id=f"o-{signal_id}", user_id=7, session_id=None,
                                           signal_id=signal_id, account="mock", broker_mode="mock", asset_id=900001,
                                           symbol="EUR/USD (MOCK)", is_otc=True, direction="up",
                                           stake=Decimal("10"), expiry_sec=60, status="pending")))


def test_accepted_fresh_signal_is_executed_once():
    clock, store, adapter, eng = build()
    _queue_signal(store, clock)
    run(eng.process_signal_orders())
    run(eng.process_signal_orders())
    assert adapter.opens == 1
    assert store.signals["sig-1"]["status"] == "EXECUTED"


def test_expired_signal_is_not_executed():
    clock, store, adapter, eng = build()
    _queue_signal(store, clock, age_sec=30)
    run(eng.process_signal_orders())
    assert adapter.opens == 0
    assert store.signals["sig-1"]["status"] == "EXPIRED"


def test_signal_not_accepted_is_not_executed():
    clock, store, adapter, eng = build()
    _queue_signal(store, clock, accepted=False)
    run(eng.process_signal_orders())
    assert adapter.opens == 0


def test_signal_trade_settled_by_reconciliation():
    clock, store, adapter, eng = build(["win"])
    _queue_signal(store, clock)
    run(eng.process_signal_orders())
    run(clock.sleep(70))
    run(eng.reconcile_round())
    [t] = store.trades.values()
    assert t.result == "win" and t.source == "signal"


def test_signal_mode_disabled_blocks_execution():
    clock, store, adapter, eng = build(overrides={"signal_mode_enabled": False})
    _queue_signal(store, clock)
    run(eng.process_signal_orders())
    assert adapter.opens == 0


def test_frequency_limit_refuses_back_to_back_signal_trades():
    clock, store, adapter, eng = build()
    _queue_signal(store, clock, "a")
    run(eng.process_signal_orders())
    _queue_signal(store, clock, "b")
    run(eng.process_signal_orders())
    assert adapter.opens == 1
    assert store.orders[2].error == "risk:too_frequent"


# ------------------------------------------------------------------ managed orders (admin trades for a user)
def _queue_managed(store, user_id=7, stake="10"):
    return run(store.create_order(OrderRow(id=0, client_order_id=f"m-{user_id}-{stake}", user_id=user_id, session_id=None,
                                           signal_id=None, account="mock", broker_mode="mock", asset_id=900001,
                                           symbol="EUR/USD (MOCK)", is_otc=True, direction="down",
                                           stake=Decimal(stake), expiry_sec=60, status="pending", managed_by=1)))


def test_managed_order_is_executed_once_and_reported():
    clock, store, adapter, eng = build()
    seen = []

    async def hook(order, status, message):
        seen.append((order.user_id, status))
    eng.on_managed_done = hook
    _queue_managed(store)
    run(eng.process_managed_orders())
    run(eng.process_managed_orders())
    assert adapter.opens == 1 and seen == [(7, "opened")]


def test_pending_managed_order_survives_reconciliation():
    clock, store, adapter, eng = build()
    o = _queue_managed(store)
    run(eng.reconcile_round())
    assert run(store.get_order(o.id)).status == "pending"


def test_personal_stop_blocks_managed_orders():
    clock, store, adapter, eng = build()
    store.flags[7] = (False, True)          # (blocked, personal stop)
    _queue_managed(store)
    run(eng.process_managed_orders())
    assert adapter.opens == 0
