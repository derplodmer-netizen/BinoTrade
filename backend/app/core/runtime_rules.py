"""Effective runtime settings: environment ceilings + admin overrides stored in the database.

Pure module (no I/O) so the merge rules can be tested directly.

Rules:
  * switches (auto trading, real trading, signal mode, referrals, scanner): effective = env AND admin;
    the admin can switch a feature off, never on when the environment forbids it;
  * risk limits (max stake, losses, trades, duration, balance share): effective = min(env, admin);
  * the global kill switch is admin-only and always wins;
  * payout floor, decision window, token prices and bonuses: admin value within a sane range.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from decimal import Decimal, InvalidOperation

SWITCHES = ("auto_trading_enabled", "real_trading_enabled", "signal_mode_enabled", "referral_enabled",
            "scanner_enabled", "paid_lessons_enabled")
LIMITS_DECIMAL = ("max_stake", "max_session_loss", "max_daily_loss", "max_balance_share")
LIMITS_INT = ("max_trades_per_session", "max_session_duration")
RANGED_INT = {
    "min_asset_payout": (50, 100),
    "signal_decision_window": (5, 120),
    "min_trade_interval_sec": (0, 3600),
    "welcome_tokens": (0, 100_000),
    "referral_tokens": (0, 100_000),
    "signal_token_cost": (0, 10_000),
    "auto_trade_token_cost": (0, 10_000),
    "deposit_bonus_tokens": (0, 100_000),
    "deposit_tokens_per_usd": (0, 1_000),
    "default_expiry": (15, 3600),
}
ADMIN_ONLY = ("global_kill_switch", "allowed_expiries", "disabled_assets")
EDITABLE = (*SWITCHES, *LIMITS_DECIMAL, *LIMITS_INT, *RANGED_INT, *ADMIN_ONLY)


@dataclass(frozen=True)
class Effective:
    auto_trading_enabled: bool
    real_trading_enabled: bool
    signal_mode_enabled: bool
    referral_enabled: bool
    scanner_enabled: bool
    paid_lessons_enabled: bool
    global_kill_switch: bool
    min_asset_payout: int
    default_expiry: int
    allowed_expiries: tuple[int, ...]
    min_stake: Decimal
    max_stake: Decimal
    max_session_loss: Decimal
    max_daily_loss: Decimal
    max_balance_share: Decimal
    max_trades_per_session: int
    max_session_duration: int
    min_trade_interval_sec: int
    signal_decision_window: int
    welcome_tokens: int
    referral_tokens: int
    signal_token_cost: int
    auto_trade_token_cost: int
    deposit_bonus_tokens: int
    deposit_tokens_per_usd: int
    disabled_assets: tuple[str, ...] = field(default_factory=tuple)

    def to_public(self) -> dict:
        d = asdict(self)
        for k, v in d.items():
            if isinstance(v, Decimal):
                d[k] = str(v)
            elif isinstance(v, tuple):
                d[k] = list(v)
        return d


class SettingError(ValueError):
    pass


def _dec(v) -> Decimal:
    try:
        d = Decimal(str(v))
    except (InvalidOperation, ValueError) as exc:
        raise SettingError(f"not a number: {v!r}") from exc
    if not d.is_finite() or d < 0:
        raise SettingError(f"must be a non-negative number: {v!r}")
    return d


def validate_override(key: str, value):
    """Normalise one admin value or raise SettingError. Returns the value to store."""
    if key not in EDITABLE:
        raise SettingError(f"unknown setting {key}")
    if key in SWITCHES or key == "global_kill_switch":
        if not isinstance(value, bool):
            raise SettingError(f"{key} must be true or false")
        return value
    if key in LIMITS_DECIMAL:
        d = _dec(value)
        if key == "max_balance_share" and d > 1:
            raise SettingError("max_balance_share must be between 0 and 1")
        return str(d)
    if key in LIMITS_INT:
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            raise SettingError(f"{key} must be a non-negative integer")
        return value
    if key in RANGED_INT:
        lo, hi = RANGED_INT[key]
        if not isinstance(value, int) or isinstance(value, bool) or not lo <= value <= hi:
            raise SettingError(f"{key} must be an integer from {lo} to {hi}")
        return value
    if key == "allowed_expiries":
        if not isinstance(value, list) or not value or not all(isinstance(x, int) and 15 <= x <= 3600 for x in value):
            raise SettingError("allowed_expiries must be a list of seconds (15..3600)")
        return sorted(set(value))
    if key == "disabled_assets":
        if not isinstance(value, list) or not all(isinstance(x, (str, int)) for x in value):
            raise SettingError("disabled_assets must be a list of asset ids")
        return sorted({str(x) for x in value})
    raise SettingError(key)  # pragma: no cover


def merge(env, overrides: dict) -> Effective:
    """env: Settings-like object; overrides: {key: stored value} from SystemSetting."""
    o = overrides or {}

    def switch(name: str, env_value: bool) -> bool:
        return bool(env_value) and o.get(name, True) is not False

    def lim_dec(name: str) -> Decimal:
        env_v = Decimal(str(getattr(env, name)))
        if name in o:
            return min(env_v, Decimal(str(o[name])))
        return env_v

    def lim_int(name: str) -> int:
        env_v = int(getattr(env, name))
        return min(env_v, int(o[name])) if name in o else env_v

    def ranged(name: str, env_value: int) -> int:
        return int(o.get(name, env_value))

    env_exp = tuple(env.expiries)
    if "allowed_expiries" in o:
        # Only expiries that the environment allows too.
        exp = tuple(x for x in o["allowed_expiries"] if x in env_exp) or env_exp
    else:
        exp = env_exp
    default_expiry = ranged("default_expiry", env.default_expiry)
    if default_expiry not in exp:
        default_expiry = exp[0]

    real_env = bool(getattr(env, "real_trading_enabled", False)) and bool(getattr(env, "binodex_real_trading", False)) \
        and not bool(getattr(env, "mock_mode", False))
    return Effective(
        auto_trading_enabled=switch("auto_trading_enabled", env.auto_trading_enabled),
        real_trading_enabled=switch("real_trading_enabled", real_env),
        signal_mode_enabled=switch("signal_mode_enabled", env.signal_mode_enabled),
        referral_enabled=switch("referral_enabled", True),
        scanner_enabled=switch("scanner_enabled", True),
        paid_lessons_enabled=o.get("paid_lessons_enabled", False) is True,
        global_kill_switch=o.get("global_kill_switch", False) is True,
        min_asset_payout=ranged("min_asset_payout", env.min_asset_payout),
        default_expiry=default_expiry,
        allowed_expiries=exp,
        min_stake=Decimal(str(env.min_stake)),
        max_stake=lim_dec("max_stake"),
        max_session_loss=lim_dec("max_session_loss"),
        max_daily_loss=lim_dec("max_daily_loss"),
        max_balance_share=lim_dec("max_balance_share"),
        max_trades_per_session=lim_int("max_trades_per_session"),
        max_session_duration=lim_int("max_session_duration"),
        min_trade_interval_sec=max(int(env.min_trade_interval_sec), ranged("min_trade_interval_sec", 0)),
        signal_decision_window=ranged("signal_decision_window", env.signal_decision_window),
        welcome_tokens=ranged("welcome_tokens", env.welcome_tokens),
        referral_tokens=ranged("referral_tokens", env.referral_tokens),
        signal_token_cost=ranged("signal_token_cost", env.signal_token_cost),
        auto_trade_token_cost=ranged("auto_trade_token_cost", env.auto_trade_token_cost),
        deposit_bonus_tokens=ranged("deposit_bonus_tokens", env.deposit_bonus_tokens),
        deposit_tokens_per_usd=ranged("deposit_tokens_per_usd", env.deposit_tokens_per_usd),
        disabled_assets=tuple(o.get("disabled_assets", ())),
    )
