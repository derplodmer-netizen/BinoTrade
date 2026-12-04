"""Managed trading: an experienced trader (an admin) opens trades on a user's Binodex account.

Only with the user's own consent (ManagedConsent): off by default, separate for the demo and the real account,
capped per trade by the user's max_stake, revocable at any time. The real account additionally needs the user's
own real-trading permission and the global REAL switch (the same checks as any order: see trading.execution).
The user's personal stop (/stop) blocks managed orders too. Every trade is audited and the user is notified.
Orders are queued (pending, managed_by=admin id) and executed by the executor process like signal orders.
"""
from __future__ import annotations

import asyncio
import uuid
from decimal import Decimal

from sqlalchemy import select

from ..core.db import session_scope
from ..core.masking import mask_name
from ..models import BrokerAccount, ManagedConsent, Trade, TradeOrder, User
from .misc import notify
from .runtime import write_audit

MAX_STAKE_CAP = Decimal("1000")


class ManagedError(Exception):
    def __init__(self, code: str, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


def defaults(settings) -> ManagedConsent:
    """What a user who never touched the switches has (MANAGED_DEFAULT_ON)."""
    on = bool(settings.managed_default_on)
    return ManagedConsent(demo=on, real=on, max_stake=settings.managed_default_max_stake)


def consent_view(m: ManagedConsent | None, settings=None) -> dict:
    if m is None:
        d = defaults(settings) if settings is not None else ManagedConsent(demo=False, real=False, max_stake=Decimal("5"))
        return {"demo": d.demo, "real": d.real, "max_stake": str(d.max_stake), "updated_at": None, "default": True}
    return {"demo": m.demo, "real": m.real, "max_stake": str(m.max_stake),
            "updated_at": m.updated_at.isoformat() if m.updated_at else None}


async def get_consent(c, user_id: int) -> dict:
    async with session_scope() as s:
        return consent_view(await s.get(ManagedConsent, user_id), c.settings)


async def real_allowed(c, user_id: int) -> bool:
    """Same rule as the executor: the user's own real-trading permission (and the operator allow-list)."""
    if not c.settings.real_allowed(user_id):
        return False
    return bool(c.guard is not None and await c.guard.accepted(user_id))


async def set_consent(c, user_id: int, *, demo: bool, real: bool, max_stake: Decimal) -> dict:
    if max_stake <= 0 or max_stake > MAX_STAKE_CAP:
        raise ManagedError("bad_stake", f"Лимит на сделку — от 1 до {MAX_STAKE_CAP} USD")
    if real and not await real_allowed(c, user_id):
        raise ManagedError("real_not_allowed", "Сначала разреши торговлю на реальном счёте в профиле", 409)
    async with session_scope() as s:
        m = await s.get(ManagedConsent, user_id, with_for_update=True)
        before = consent_view(m, c.settings)
        if m is None:
            m = ManagedConsent(user_id=user_id)
            s.add(m)
        m.demo, m.real, m.max_stake = demo, real, max_stake
        await s.flush()
        after = consent_view(m)
    await write_audit(user_id, "USER", "managed.consent", target_type="user", target_id=user_id,
                      before=before, after=after, via="miniapp")
    return after


async def consenting_users(c) -> list[dict]:
    """Users who allowed managed trading, with their balances on the allowed accounts."""
    # users with an explicit choice, plus (when defaults are on) every linked user who never changed it
    allowed = (ManagedConsent.demo.is_(True)) | (ManagedConsent.real.is_(True))
    if c.settings.managed_default_on:
        allowed = allowed | ManagedConsent.user_id.is_(None)
    async with session_scope() as s:
        rows = (await s.execute(
            select(ManagedConsent, User, BrokerAccount)
            .select_from(User)
            .join(BrokerAccount, BrokerAccount.user_id == User.id)
            .outerjoin(ManagedConsent, ManagedConsent.user_id == User.id)
            .where(allowed)
            .order_by(User.id.desc()).limit(200))).all()

    async def balance(uid: int, account: str):
        adapter = c.adapters.get(account)
        if adapter is None:
            return None
        try:
            return str(await asyncio.wait_for(adapter.balance(uid), timeout=6))
        except Exception:
            return None

    out = []
    for m, u, acc in rows:
        m = m or defaults(c.settings)
        accounts = [a for a, ok in (("demo", m.demo), ("real", m.real and await real_allowed(c, u.id))) if ok]
        if not accounts:
            continue
        bals = await asyncio.gather(*(balance(u.id, a) for a in accounts))
        out.append({
            "user_id": u.id, "name": u.first_name or u.username or str(u.id), "username": u.username,
            "linked": acc is not None and acc.status == "active", "kill_switch": u.kill_switch, "blocked": u.is_blocked,
            "consent": consent_view(m, c.settings), "balances": dict(zip(accounts, bals)),
        })
    return out


async def place(c, admin_id: int, admin_role: str, *, user_id: int, account: str, asset_id: int,
                direction: str, stake: Decimal, expiry_sec: int) -> dict:
    eff = await c.runtime.effective()
    if direction not in ("up", "down"):
        raise ManagedError("bad_direction", "Направление: up или down")
    if expiry_sec not in eff.allowed_expiries:
        raise ManagedError("bad_expiry", "Это время сделки не разрешено")
    adapter = c.adapters.get(account)
    if adapter is None:
        raise ManagedError("account_unavailable", "Этот счёт сейчас недоступен", 409)
    async with session_scope() as s:
        m = await s.get(ManagedConsent, user_id) or defaults(c.settings)
        u = await s.get(User, user_id)
        acc = await s.get(BrokerAccount, (user_id, "binodex"))
    if u is None:
        raise ManagedError("not_found", "Пользователь не найден", 404)
    if not getattr(m, account if account in ("demo", "real") else "demo", False):
        raise ManagedError("no_consent", "Пользователь не разрешил управление этим счётом", 403)
    if acc is None or acc.status != "active":
        raise ManagedError("not_linked", "У пользователя не подключён Binodex", 409)
    if account == "real" and not await real_allowed(c, user_id):
        raise ManagedError("real_not_allowed", "Пользователь не принял условия торговли на реальном счёте", 409)
    if stake > m.max_stake:
        raise ManagedError("over_limit", f"Лимит пользователя на сделку — {m.max_stake} USD", 409)
    if stake < eff.min_stake or stake > eff.max_stake:
        raise ManagedError("bad_stake", f"Ставка — от {eff.min_stake} до {eff.max_stake} USD")

    assets = await adapter.assets(user_id, expiry_sec, 0)
    a = next((x for x in assets if x.asset_id == asset_id), None)
    if a is None:
        raise ManagedError("bad_asset", "Пара недоступна для этого времени сделки", 409)

    async with session_scope() as s:
        o = TradeOrder(client_order_id=str(uuid.uuid4()), user_id=user_id, account=account,
                       broker_mode=adapter.name, asset_id=a.asset_id, symbol=a.symbol, is_otc=a.is_otc,
                       direction=direction, stake=stake, expiry_sec=expiry_sec, status="pending",
                       managed_by=admin_id)
        s.add(o)
        await s.flush()
        order_id = o.id
    await write_audit(admin_id, admin_role, "managed.trade", target_type="user", target_id=user_id,
                      after={"order_id": order_id, "account": account, "symbol": a.symbol, "direction": direction,
                             "stake": str(stake), "expiry_sec": expiry_sec})
    return {"order_id": order_id, "symbol": a.symbol, "status": "pending"}


async def orders(user_id: int | None = None, limit: int = 50) -> list[dict]:
    async with session_scope() as s:
        q = (select(TradeOrder, Trade, User).join(User, User.id == TradeOrder.user_id)
             .outerjoin(Trade, Trade.order_id == TradeOrder.id)
             .where(TradeOrder.managed_by.is_not(None)))
        if user_id is not None:
            q = q.where(TradeOrder.user_id == user_id)
        rows = (await s.execute(q.order_by(TradeOrder.id.desc()).limit(limit))).all()
    return [{
        "order_id": o.id, "user_id": o.user_id, "name": mask_name(u.first_name or u.username) if user_id is None else None,
        "account": o.account, "symbol": o.symbol, "direction": o.direction, "stake": str(o.stake),
        "expiry_sec": o.expiry_sec, "status": o.status, "error": o.error,
        "result": t.result if t is not None else None, "pnl": str(t.pnl) if t is not None else None,
        "created_at": o.created_at.isoformat(),
    } for o, t, u in rows]


async def on_done(order, status: str, message: str) -> None:
    """Tell the user about every trade placed on their account."""
    arrow = "вверх" if order.direction == "up" else "вниз"
    acc = "реальном" if order.account == "real" else "демо"
    if status == "opened":
        text = (f"Трейдер открыл сделку на твоём {acc}-счёте: {order.symbol} {arrow}, ${order.stake}, "
                f"{order.expiry_sec} с. Отключить управление можно в профиле.")
    else:
        text = f"Сделка трейдера на твоём {acc}-счёте не открыта: {message[:160]}"
    await notify(order.user_id, "managed_trade", text, f"managed:{order.id}:{status}", {"route": "profile"})

