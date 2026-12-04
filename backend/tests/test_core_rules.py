"""RiskManager, runtime settings merge, permissions, Telegram auth, token ledger."""
from __future__ import annotations

import json
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.admin.permissions import can, grantable, resolve_role, setting_permission
from app.core.runtime_rules import SettingError, merge, validate_override
from app.core.telegram_auth import (
    AuthError,
    issue_session,
    read_session,
    sign_init_data,
    validate_init_data,
)
from app.tokens.service import (
    InsufficientTokens,
    MemoryTokenStore,
    TokenRuleError,
    TokenService,
)
from app.trading.risk import (
    RiskContext,
    RiskLimits,
    check_order,
    validate_session_config,
)

from .helpers import Env, run

NOW = datetime(2026, 11, 30, 12, tzinfo=timezone.utc)
LIMITS = RiskLimits(min_stake=Decimal("1"), max_stake=Decimal("100"), max_balance_share=Decimal("0.05"),
                    max_daily_loss=Decimal("50"), max_session_loss=Decimal("30"), max_trades=5,
                    budget=Decimal("40"), min_trade_interval_sec=10)


def ctx(**kw) -> RiskContext:
    base = dict(now=NOW, account="demo", source="auto", stake=Decimal("10"), balance=Decimal("1000"),
                global_kill_switch=False, user_kill_switch=False, user_blocked=False, feature_enabled=True,
                real_enabled=False, broker_connected=True, unresolved_order=False, daily_loss=Decimal("0"))
    base.update(kw)
    return RiskContext(**base)


# ------------------------------------------------------------------ RiskManager
def test_risk_allows_normal_order():
    assert check_order(LIMITS, ctx()).ok


@pytest.mark.parametrize("kw,code,stop", [
    ({"global_kill_switch": True}, "global_kill_switch", True),
    ({"user_kill_switch": True}, "user_kill_switch", True),
    ({"user_blocked": True}, "user_blocked", True),
    ({"feature_enabled": False}, "feature_disabled", True),
    ({"account": "???"}, "unknown_account", True),
    ({"account": "real"}, "real_disabled", True),
    ({"broker_connected": False}, "broker_unavailable", True),
    ({"unresolved_order": True}, "unresolved_order", True),
    ({"duplicate": True}, "duplicate", False),
    ({"stake": Decimal("0.5")}, "stake_too_small", True),
    ({"stake": Decimal("150")}, "stake_too_large", True),
    ({"balance": None}, "balance_unknown", True),
    ({"balance": Decimal("5")}, "no_balance", True),
    ({"balance": Decimal("100")}, "balance_share", True),
    ({"daily_loss": Decimal("45")}, "daily_loss", True),
    ({"session_loss": Decimal("25")}, "session_loss", True),
    ({"trades_done": 5}, "max_trades", True),
    ({"session_ends_at": NOW}, "session_time", True),
    ({"last_trade_at": NOW - timedelta(seconds=3)}, "too_frequent", False),
    ({"stake": Decimal("NaN")}, "bad_stake", True),
])
def test_risk_denials(kw, code, stop):
    d = check_order(LIMITS, ctx(**kw))
    assert not d.ok and d.code == code and d.stop is stop


def test_real_allowed_only_when_enabled():
    assert check_order(LIMITS, ctx(account="real", real_enabled=True)).ok


def test_budget_limit():
    lim = RiskLimits(**{**LIMITS.__dict__, "max_session_loss": Decimal("100"), "budget": Decimal("15")})
    assert check_order(lim, ctx(session_loss=Decimal("10"))).code == "budget"


def test_session_config_validation():
    errs = validate_session_config(LIMITS, stake=Decimal("10"), max_trades=50, session_loss=Decimal("5"),
                                   budget=Decimal("5"), duration_sec=30, max_trades_cap=20, max_duration=3600,
                                   max_session_loss_cap=Decimal("100"))
    assert len(errs) == 4


# ------------------------------------------------------------------ runtime settings
def test_admin_can_tighten_but_not_loosen_limits():
    eff = merge(Env(), {"max_stake": "500", "max_daily_loss": "20"})
    assert eff.max_stake == Decimal("100")          # env ceiling wins
    assert eff.max_daily_loss == Decimal("20")      # stricter admin value wins


def test_admin_cannot_enable_real_trading_against_env():
    assert merge(Env(), {"real_trading_enabled": True}).real_trading_enabled is False
    env = Env(real_trading_enabled=True, binodex_real_trading=True, mock_mode=False)
    assert merge(env, {}).real_trading_enabled is True
    assert merge(env, {"real_trading_enabled": False}).real_trading_enabled is False


def test_expiries_limited_to_env_and_default_kept_valid():
    eff = merge(Env(), {"allowed_expiries": [120, 999], "default_expiry": 60})
    assert eff.allowed_expiries == (120,)
    assert eff.default_expiry == 120


def test_validate_override():
    assert validate_override("min_asset_payout", 85) == 85
    for key, value in [("min_asset_payout", 20), ("max_stake", "-1"), ("auto_trading_enabled", "yes"),
                       ("nope", 1), ("max_balance_share", "2"), ("allowed_expiries", [5])]:
        with pytest.raises(SettingError):
            validate_override(key, value)


# ------------------------------------------------------------------ permissions
def test_roles():
    assert resolve_role(1, 1, None) == "OWNER"
    assert resolve_role(2, 1, "OWNER") == "USER"            # OWNER cannot be stored, only env
    assert resolve_role(2, 1, "ADMIN") == "ADMIN"
    assert can("SUPPORT", "users.read") and not can("SUPPORT", "tokens.credit")
    assert not can("ADMIN", "roles.manage") and can("OWNER", "roles.manage")
    assert setting_permission("real_trading_enabled") == "trading.real_switch"
    assert not can("ADMIN", "trading.real_switch")
    assert grantable("OWNER", "ADMIN") and not grantable("ADMIN", "SUPPORT") and not grantable("OWNER", "OWNER")


# ------------------------------------------------------------------ Telegram initData + sessions
BOT = "123456:TEST-TOKEN"


def _init(**over):
    fields = {"auth_date": int(time.time()), "query_id": "AAE", "user": {"id": 42, "first_name": "Ann", "username": "ann"}}
    fields.update(over)
    return sign_init_data(fields, BOT)


def test_init_data_valid():
    u = validate_init_data(_init(start_param="ref_ABC"), BOT, 86400)
    assert u.id == 42 and u.username == "ann" and u.start_param == "ref_ABC"


def test_init_data_tampered_rejected():
    data = _init().replace("ann", "eve")
    with pytest.raises(AuthError):
        validate_init_data(data, BOT, 86400)


def test_init_data_other_bot_rejected():
    with pytest.raises(AuthError):
        validate_init_data(_init(), "999:OTHER", 86400)


def test_init_data_expired_and_future_rejected():
    with pytest.raises(AuthError):
        validate_init_data(_init(auth_date=int(time.time()) - 100_000), BOT, 86400)
    with pytest.raises(AuthError):
        validate_init_data(_init(auth_date=int(time.time()) + 3600), BOT, 86400)


def test_init_data_without_user_rejected():
    data = sign_init_data({"auth_date": int(time.time()), "user": json.dumps({"first_name": "x"})}, BOT)
    with pytest.raises(AuthError):
        validate_init_data(data, BOT, 86400)


def test_session_token_roundtrip_and_expiry():
    secret = "s" * 40
    tok, _ = issue_session(42, secret, 60)
    assert read_session(tok, secret) == 42
    with pytest.raises(AuthError):
        read_session(tok, "x" * 40)
    old, _ = issue_session(42, secret, 60, now=time.time() - 3600)
    with pytest.raises(AuthError):
        read_session(old, secret)


# ------------------------------------------------------------------ tokens
def test_ledger_welcome_once_and_spend_refund():
    svc = TokenService(MemoryTokenStore())
    assert run(svc.welcome(1, 60)).applied
    assert not run(svc.welcome(1, 60)).applied               # /start twice -> one bonus
    assert run(svc.balance(1)) == 60
    run(svc.spend(1, 5, "auto_trade", "sess-1"))
    assert not run(svc.spend(1, 5, "auto_trade", "sess-1")).applied   # retry does not double-charge
    assert run(svc.balance(1)) == 55
    assert run(svc.refund(1, 5, "auto_trade", "sess-1", "no trades")).applied
    assert not run(svc.refund(1, 5, "auto_trade", "sess-1", "again")).applied
    assert run(svc.refund(1, 5, "auto_trade", "never-spent", "x")) is None
    assert run(svc.balance(1)) == 60


def test_ledger_never_negative():
    svc = TokenService(MemoryTokenStore())
    run(svc.welcome(1, 3))
    with pytest.raises(InsufficientTokens):
        run(svc.spend(1, 5, "signal", "s1"))
    assert run(svc.balance(1)) == 3


def test_every_change_has_a_ledger_row():
    store = MemoryTokenStore()
    svc = TokenService(store)
    run(svc.welcome(1, 10))
    run(svc.admin_credit(99, 1, 7, "compensation", "req-1"))
    run(svc.admin_debit(99, 1, 2, "correction", "req-2"))
    run(svc.admin_credit(99, 1, 7, "compensation", "req-1"))     # same request key -> ignored
    assert sum(e["delta"] for e in store.ledger if e["user_id"] == 1) == run(svc.balance(1)) == 15
    with pytest.raises(TokenRuleError):
        run(svc.admin_credit(99, 1, 5, "  ", "req-3"))


def test_referral_and_deposit_bonus_rules():
    svc = TokenService(MemoryTokenStore())
    with pytest.raises(TokenRuleError):
        run(svc.referral_reward(5, 5, 1, "broker_linked", 50))
    assert run(svc.referral_reward(5, 6, 1, "broker_linked", 50)).applied
    assert not run(svc.referral_reward(5, 6, 1, "broker_linked", 50)).applied
    assert run(svc.deposit_bonus(6, "binodex", 84021, 20)).applied
    assert not run(svc.deposit_bonus(6, "binodex", 84021, 20)).applied
    assert run(svc.balance(5)) == 50 and run(svc.balance(6)) == 20


# ------------------------------------------------------------------ referral-only access
def test_access_requires_partner_registration():
    from app.core.access import decide
    base = dict(required=True, mock_mode=False, role="USER")
    assert decide(**base, linked=False, is_partner_client=None).reason == "not_linked"
    assert decide(**base, linked=True, is_partner_client=False).reason == "not_partner"
    assert decide(**base, linked=True, is_partner_client=None).reason == "not_partner"   # unknown never grants
    assert decide(**base, linked=True, is_partner_client=True).granted


def test_access_exemptions():
    from app.core.access import decide
    assert decide(required=True, mock_mode=False, role="ADMIN", linked=False, is_partner_client=None).granted
    assert decide(required=True, mock_mode=True, role="USER", linked=False, is_partner_client=None).granted
    assert decide(required=False, mock_mode=False, role="USER", linked=False, is_partner_client=None).granted


def test_deposit_bonus_once_per_deposit_number():
    svc = TokenService(MemoryTokenStore())
    assert run(svc.deposit_bonus_nth(1, 555, 1, 20)).applied
    assert not run(svc.deposit_bonus_nth(1, 555, 1, 20)).applied      # same deposit seen again
    assert run(svc.deposit_bonus_nth(1, 555, 2, 20)).applied
    assert run(svc.deposit_bonus_nth(1, 555, 3, 0)) is None             # bonus switched off
    assert run(svc.balance(1)) == 40


def test_deposit_tiers_and_split():
    from app.tokens.service import parse_tiers, split_new_deposits, tokens_for_deposit
    tiers = parse_tiers("100:60,50:20,200:140,bad,400:320")
    assert tiers == [(50, 20), (100, 60), (200, 140), (400, 320)]
    assert tokens_for_deposit(49.99, tiers) == 0
    assert tokens_for_deposit(50, tiers) == 20
    assert tokens_for_deposit(199.99, tiers) == 60
    assert tokens_for_deposit(10_000, tiers) == 320
    assert split_new_deposits(1, 150.0, 150.0) == [150.0]
    assert split_new_deposits(3, 500.0, 300.0) == [100.0, 100.0, 300.0]
    assert split_new_deposits(2, None, 80.0) == [None, None]


def test_ticker_name_mask():
    from app.core.masking import mask_name
    assert mask_name("Алексей") == "А******"
    assert mask_name("Ян") == "Я***"
    assert mask_name("@ivan_petrov_long") == "I*******"
    assert mask_name(None) == "Трейдер" and mask_name("  ") == "Трейдер"


def test_welcome_bonus_once_per_account():
    svc = TokenService(MemoryTokenStore())
    assert run(svc.deposit_welcome(1, 777, 10)).applied
    assert not run(svc.deposit_welcome(1, 777, 10)).applied
    assert run(svc.balance(1)) == 10


def test_platform_trade_link_pair_format():
    import pytest
    pytest.importorskip("httpx")
    from app.brokers.binodex.partner_api import trade_link
    link = trade_link("https://binodex.app/", symbol="EUR/USD OTC", is_otc=True, expiry_sec=15, account=None)
    assert link == "https://binodex.app/?pair=EUR_USD-OTC&expiry=30"


def test_let_in_lists():
    from app.core.access import decide
    base = dict(required=True, mock_mode=False, role="USER")
    assert decide(**base, linked=False, is_partner_client=None, allowed_user=True).granted
    assert not decide(**base, linked=True, is_partner_client=False).granted
    assert decide(**base, linked=True, is_partner_client=False, allowed_account=True).granted
    assert not decide(**base, linked=False, is_partner_client=None, allowed_account=True).granted


def test_let_in_ids_parsing():
    import pytest
    pytest.importorskip("pydantic_settings")
    from app.core.config import Settings
    s = Settings(access_allow_tg_ids="123, 456;789", access_allow_binodex_ids="5550001")
    assert s.allowed_tg(456) and s.allowed_tg(789) and not s.allowed_tg(1)
    assert s.allowed_binodex(5550001) and not s.allowed_binodex(None)
