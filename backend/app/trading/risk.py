"""RiskManager: one server-side gate that every order passes before it is sent (auto trade and signal execution).

Pure functions on plain data, so no UI module or API route can skip or reorder the checks.
Losses are measured on CONFIRMED results only; the stake of the order being checked counts as fully at risk.

Codes that stop an auto-trade session (stop=True) vs. codes that only refuse this one order (stop=False)
are part of the decision, so the engine never guesses.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

ACCOUNTS = ("demo", "real", "mock")


@dataclass(frozen=True)
class RiskLimits:
    min_stake: Decimal
    max_stake: Decimal
    max_balance_share: Decimal           # 0..1
    max_daily_loss: Decimal
    max_session_loss: Decimal | None     # None for single signal trades
    max_trades: int | None
    budget: Decimal | None               # session trading budget (sum of stakes at risk)
    min_trade_interval_sec: int


@dataclass(frozen=True)
class RiskContext:
    now: datetime
    account: str                         # demo | real | mock; anything else = unknown mode
    source: str                          # auto | signal
    stake: Decimal
    balance: Decimal | None              # None = balance unknown (API problem)
    global_kill_switch: bool
    user_kill_switch: bool
    user_blocked: bool
    feature_enabled: bool                # auto trading or signal mode switch
    real_enabled: bool                   # effective real trading switch for this user
    broker_connected: bool
    unresolved_order: bool               # an earlier order has no known outcome
    daily_loss: Decimal                  # realised loss today on this account, positive number
    session_loss: Decimal = Decimal("0")  # realised loss of the session, positive number
    session_spent: Decimal = Decimal("0")  # stakes already used in the session (budget)
    trades_done: int = 0
    session_ends_at: datetime | None = None
    last_trade_at: datetime | None = None
    duplicate: bool = False              # same client order id / signal already executed


@dataclass(frozen=True)
class RiskDecision:
    ok: bool
    code: str = "ok"
    message: str = ""
    stop: bool = False

    @classmethod
    def allow(cls) -> "RiskDecision":
        return cls(True)


def _deny(code: str, message: str, stop: bool) -> RiskDecision:
    return RiskDecision(False, code, message, stop)


def check_order(limits: RiskLimits, ctx: RiskContext) -> RiskDecision:
    # --- hard stops, in priority order
    if ctx.global_kill_switch:
        return _deny("global_kill_switch", "Торговля остановлена администратором (глобальный стоп)", True)
    if ctx.user_blocked:
        return _deny("user_blocked", "Аккаунт ограничен администратором", True)
    if ctx.user_kill_switch:
        return _deny("user_kill_switch", "Включён личный стоп торговли", True)
    if not ctx.feature_enabled:
        return _deny("feature_disabled", "Режим отключён администратором", True)
    if ctx.account not in ACCOUNTS:
        return _deny("unknown_account", "Неизвестный режим счёта — торговля невозможна", True)
    if ctx.account == "real" and not ctx.real_enabled:
        return _deny("real_disabled", "Торговля на реальном счёте не разрешена", True)
    if not ctx.broker_connected:
        return _deny("broker_unavailable", "Нет соединения с брокером", True)
    if ctx.unresolved_order:
        return _deny("unresolved_order", "Результат предыдущей заявки не подтверждён", True)
    if ctx.duplicate:
        return _deny("duplicate", "Эта заявка уже исполнялась", False)

    # --- session lifetime
    if ctx.session_ends_at is not None and ctx.now >= ctx.session_ends_at:
        return _deny("session_time", "Время сессии истекло", True)
    if limits.max_trades is not None and ctx.trades_done >= limits.max_trades:
        return _deny("max_trades", "Достигнуто максимальное число сделок", True)

    # --- money
    stake = ctx.stake
    if not stake.is_finite() or stake <= 0:
        return _deny("bad_stake", "Некорректная сумма сделки", True)
    if stake < limits.min_stake:
        return _deny("stake_too_small", f"Минимальная сумма сделки — ${limits.min_stake}", True)
    if stake > limits.max_stake:
        return _deny("stake_too_large", f"Сумма больше лимита ${limits.max_stake}", True)
    if ctx.balance is None:
        return _deny("balance_unknown", "Баланс счёта недоступен", True)
    if stake > ctx.balance:
        return _deny("no_balance", "Недостаточно средств на счёте", True)
    if limits.max_balance_share > 0 and stake > (ctx.balance * limits.max_balance_share).quantize(Decimal("0.01")):
        share = (limits.max_balance_share * 100).normalize()
        return _deny("balance_share", f"Ставка больше {share}% баланса", True)
    if ctx.daily_loss + stake > limits.max_daily_loss:
        return _deny("daily_loss", "Достигнут дневной лимит убытка", True)
    if limits.max_session_loss is not None and ctx.session_loss + stake > limits.max_session_loss:
        return _deny("session_loss", "Достигнут лимит убытка сессии", True)
    if limits.budget is not None and ctx.session_loss + stake > limits.budget:
        return _deny("budget", "Торговый бюджет сессии исчерпан", True)

    # --- frequency (refuses this order only; Binodex itself allows 10 trades / 5 s per user)
    if ctx.last_trade_at is not None and limits.min_trade_interval_sec > 0:
        gap = (ctx.now - ctx.last_trade_at).total_seconds()
        if gap < limits.min_trade_interval_sec:
            return _deny("too_frequent", f"Слишком частые сделки: подожди {int(limits.min_trade_interval_sec - gap) + 1} с",
                         False)
    return RiskDecision.allow()


def validate_session_config(limits: RiskLimits, *, stake: Decimal, max_trades: int, session_loss: Decimal,
                            budget: Decimal, duration_sec: int, max_trades_cap: int, max_duration: int,
                            max_session_loss_cap: Decimal) -> list[str]:
    """Errors in a user's auto-trade form before the confirmation screen."""
    errs = []
    if not (limits.min_stake <= stake <= limits.max_stake):
        errs.append(f"Ставка — от ${limits.min_stake} до ${limits.max_stake}")
    if not 1 <= max_trades <= max_trades_cap:
        errs.append(f"Число сделок — от 1 до {max_trades_cap}")
    if not (Decimal("0") < session_loss <= max_session_loss_cap):
        errs.append(f"Лимит убытка сессии — до ${max_session_loss_cap}")
    if session_loss < stake:
        errs.append("Лимит убытка сессии не может быть меньше ставки")
    if budget < stake:
        errs.append("Бюджет не может быть меньше ставки")
    if not 60 <= duration_sec <= max_duration:
        errs.append(f"Длительность — от 1 минуты до {max_duration // 60} минут")
    if session_loss > limits.max_daily_loss:
        errs.append(f"Лимит убытка сессии больше дневного лимита ${limits.max_daily_loss}")
    return errs
