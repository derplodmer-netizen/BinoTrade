"""Referral program. A referral is created once, at the first registration of a NEW user through a link
(not for an existing user, not for oneself). The reward is paid once, when the referred user links a broker
account (a Binodex account can be linked to one profile only), so empty Telegram accounts earn nothing."""
from __future__ import annotations

import logging

from sqlalchemy import func, select

from ..core.db import session_scope
from ..models import Referral, ReferralReward, TokenLedger, User
from ..tokens.service import TokenService
from .users import add_activity, anon_name

log = logging.getLogger("referrals")
REWARD_EVENT = "broker_linked"


async def reward_on_broker_link(tokens: TokenService, referred_id: int, amount: int, enabled: bool) -> int:
    if not enabled or amount <= 0:
        return 0
    async with session_scope() as s:
        ref = (await s.execute(select(Referral).where(Referral.referred_id == referred_id))).scalar()
        if ref is None or ref.referrer_id == referred_id:
            return 0
        referrer = await s.get(User, ref.referrer_id)
        if referrer is None or referrer.is_blocked:
            return 0
        ref_id, referrer_id = ref.id, ref.referrer_id
    res = await tokens.referral_reward(referrer_id, referred_id, ref_id, REWARD_EVENT, amount)
    if res is None or not res.applied:
        return 0
    async with session_scope() as s:
        s.add(ReferralReward(referral_id=ref_id, referrer_id=referrer_id, event=REWARD_EVENT, amount=amount,
                             ledger_id=res.entry_id))
        ref = await s.get(Referral, ref_id)
        ref.status = "rewarded"
    await add_activity("referral", f"{anon_name(referrer_id)} получил реферальный бонус", user_id=referrer_id)
    log.info("referral %s rewarded: %s tokens to %s", ref_id, amount, referrer_id)
    return amount


async def summary(user_id: int, bot_username: str | None) -> dict:
    async with session_scope() as s:
        u = await s.get(User, user_id)
        invited = (await s.execute(select(func.count()).select_from(Referral)
                                   .where(Referral.referrer_id == user_id))).scalar_one()
        qualified = (await s.execute(select(func.count()).select_from(Referral).where(
            Referral.referrer_id == user_id, Referral.status == "rewarded"))).scalar_one()
        earned = (await s.execute(select(func.coalesce(func.sum(TokenLedger.delta), 0)).where(
            TokenLedger.user_id == user_id, TokenLedger.kind == "referral"))).scalar_one()
        history = (await s.execute(select(TokenLedger).where(TokenLedger.user_id == user_id,
                                                             TokenLedger.kind == "referral")
                                   .order_by(TokenLedger.id.desc()).limit(50))).scalars().all()
    link = f"https://t.me/{bot_username}?startapp=ref_{u.ref_code}" if bot_username else None
    return {"code": u.ref_code, "link": link, "invited": invited, "qualified": qualified, "earned": int(earned),
            "history": [{"amount": h.delta, "at": h.created_at.isoformat(), "reason": h.reason} for h in history]}
