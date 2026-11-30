"""RealGuard (ported from KAIRO VISION PRODUCTION). BinoTrade changes: there is no martingale, so the
"series" check is fixed stake x remaining trades of the session; realised loss is read from the BinoTrade
`trades` table (account='real', Decimal pnl). The server switch is now BINODEX_REAL_TRADING AND
REAL_TRADING_ENABLED AND the admin runtime switch (Settings.real_allowed + engine checks).

Original description: what must hold before the bot may trade on a user's REAL BinoDex account.

Checked before a session is prepared and again before every single trade (see BinoDexBroker):
  1. the server switch BINODEX_REAL_TRADING is on (the owner turned it on after the BinoDex grant);
  2. the user explicitly accepted the real-account terms in the mini app (stored with the time and the
     limits in force at that moment, users.settings["real_terms"]);
  3. the daily loss limit, when there is one: the user sets it himself in the mini app (optional,
     users.settings["real_loss_limit"]); the owner may also set a server-wide cap (BINODEX_REAL_DAILY_LOSS, 0 = none).
     The stricter one applies: realised real-account loss today (UTC) plus the stake at risk must stay within it.
     Only one trade is open at a time, so this bounds the day's loss;
  4. optional owner cap on a single trade (BINODEX_REAL_MAX_STAKE, 0 = none; the whole series is checked up front).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from decimal import Decimal

from sqlalchemy import func, select

from ...core.db import session_scope
from ...models import Trade, User

REAL_MODE = "bdx_real"
TERMS_VERSION = 1


def series_stakes(base_cents: int, trades: int, _unused: float = 1.0) -> list[int]:
    """Fixed stake for every trade of the session (BinoTrade has no martingale)."""
    return [base_cents] * max(1, trades)


class RealGuard:
    def __init__(self, settings, clock=None) -> None:
        self.s = settings
        self._clock = clock or (lambda: datetime.now(timezone.utc))

    @property
    def max_stake_cents(self) -> int | None:
        v = self.s.binodex_real_max_stake
        return int(round(v * 100)) if v and v > 0 else None

    async def user_loss_limit(self, user_id: int) -> float | None:
        async with session_scope() as s:
            user = await s.get(User, user_id)
            v = (user.settings or {}).get("real_loss_limit") if user else None
        return float(v) if isinstance(v, (int, float)) and v > 0 else None

    async def set_user_loss_limit(self, user_id: int, value: float | None) -> None:
        async with session_scope() as s:
            user = await s.get(User, user_id)
            settings = dict(user.settings or {})
            if value and value > 0:
                settings["real_loss_limit"] = round(float(value), 2)
            else:
                settings.pop("real_loss_limit", None)
            user.settings = settings

    async def daily_loss_cents(self, user_id: int) -> int | None:
        """The stricter of the user's own limit and the owner's cap; None = no daily limit."""
        caps = [v for v in (await self.user_loss_limit(user_id), self.s.binodex_real_daily_loss) if v and v > 0]
        return int(round(min(caps) * 100)) if caps else None

    async def limits(self, user_id: int) -> dict:
        daily = await self.daily_loss_cents(user_id)
        return {"max_stake": self.s.binodex_real_max_stake if self.max_stake_cents else None,
                "daily_loss": daily / 100 if daily is not None else None,
                "user_daily_loss": await self.user_loss_limit(user_id),
                "owner_daily_loss": self.s.binodex_real_daily_loss if self.s.binodex_real_daily_loss > 0 else None}

    # ------------------------------------------------------------------ terms
    async def accepted(self, user_id: int) -> bool:
        async with session_scope() as s:
            user = await s.get(User, user_id)
            terms = (user.settings or {}).get("real_terms") if user else None
        return bool(terms and terms.get("version") == TERMS_VERSION)

    async def accept(self, user_id: int) -> dict:
        terms = {"version": TERMS_VERSION, "at": self._clock().isoformat(), **await self.limits(user_id)}
        async with session_scope() as s:
            user = await s.get(User, user_id)
            user.settings = (user.settings or {}) | {"real_terms": terms}
        return terms

    async def revoke(self, user_id: int) -> None:
        async with session_scope() as s:
            user = await s.get(User, user_id)
            settings = dict(user.settings or {})
            settings.pop("real_terms", None)
            user.settings = settings

    # ------------------------------------------------------------------ money
    async def loss_today_cents(self, user_id: int) -> int:
        now = self._clock()
        start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        async with session_scope() as s:
            pnl = (await s.execute(select(func.coalesce(func.sum(Trade.pnl), 0)).where(
                Trade.user_id == user_id, Trade.broker_mode == REAL_MODE, Trade.opened_at >= start,
                Trade.opened_at < start + timedelta(days=1)))).scalar_one()
        return max(0, -int((Decimal(pnl) * 100).to_integral_value()))

    async def check_user(self, user_id: int) -> tuple[str, str] | None:
        if not self.s.binodex_real_trading:
            return "real_disabled", "Торговля на реальном счёте выключена"
        if not self.s.real_allowed(user_id):
            return "real_not_allowed", "Торговля на реальном счёте пока открыта не всем — обратись в поддержку"
        if not await self.accepted(user_id):
            return "real_not_accepted", "Подтверди условия торговли на реальном счёте"
        return None

    async def check_series(self, user_id: int, base_cents: int, knees: int, multiplier: float) -> tuple[str, str] | None:
        stakes = series_stakes(base_cents, knees, multiplier)
        if self.max_stake_cents is not None and max(stakes) > self.max_stake_cents:
            return ("real_stake_limit", f"На реальном счёте сделка не больше ${self.s.binodex_real_max_stake:g}")
        daily = await self.daily_loss_cents(user_id)
        if daily is None:
            return None
        left = daily - await self.loss_today_cents(user_id)
        if left <= 0:
            return "real_daily_limit", "Дневной лимит убытка на реальном счёте исчерпан — продолжить можно завтра"
        if sum(stakes) > left:
            return ("real_daily_limit", f"Сессия может потерять до ${sum(stakes) / 100:,.2f}, а до дневного лимита "
                    f"осталось ${left / 100:,.2f} — уменьши ставку или число сделок")
        return None

    async def check_trade(self, user_id: int, stake_cents: int) -> tuple[str, str] | None:
        if self.max_stake_cents is not None and stake_cents > self.max_stake_cents:
            return "real_stake_limit", f"Сделка больше лимита ${self.s.binodex_real_max_stake:g} для реального счёта"
        daily = await self.daily_loss_cents(user_id)
        if daily is not None and await self.loss_today_cents(user_id) + stake_cents > daily:
            return "real_daily_limit", "Достигнут дневной лимит убытка на реальном счёте — сессия остановлена"
        return None
