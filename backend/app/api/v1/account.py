"""/auth, /users, /tokens, /referrals, /statistics, /activity"""
from __future__ import annotations

from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from ...core.db import session_scope
from ...core.telegram_auth import AuthError, issue_session, validate_init_data
from ...models import BrokerAccount, TokenLedger, UserSettings
from ...services import referrals as referral_svc
from ...services import sessions as session_svc
from ...services import stats as stats_svc
from ...services.misc import activity_feed
from ...services.users import get_or_create
from ..deps import ApiError, Principal, access_of, container, current_user, ip_rate_limit, member, rate_limited

router = APIRouter()


def deposit_tiers_view(settings) -> list[dict]:
    from ...tokens.service import parse_tiers
    tiers = parse_tiers(settings.deposit_token_tiers)
    welcome = []
    if settings.deposit_welcome_tokens > 0 and tiers and settings.deposit_welcome_min_usd < tiers[0][0]:
        welcome = [{"min": settings.deposit_welcome_min_usd, "max": tiers[0][0] - 1,
                    "tokens": settings.deposit_welcome_tokens, "popular": False, "welcome": True}]
    return welcome + [{"min": lo, "max": (tiers[i + 1][0] - 1) if i + 1 < len(tiers) else None, "tokens": t,
             "popular": lo == settings.deposit_popular_tier} for i, (lo, t) in enumerate(tiers)]


# ------------------------------------------------------------------ auth
class TelegramAuth(BaseModel):
    init_data: str = Field(min_length=10, max_length=8192)


@router.post("/auth/telegram", tags=["auth"])
async def auth_telegram(body: TelegramAuth, request: Request, c=Depends(container)):
    """Validate Telegram initData on the server and issue a short-lived API session (JWT)."""
    await ip_rate_limit(request, "auth", 30, 60)
    s = c.settings
    try:
        tg = validate_init_data(body.init_data, s.bot_token, s.init_data_ttl_sec)
    except AuthError as exc:
        raise ApiError("bad_init_data", f"Авторизация Telegram не пройдена: {exc}", 401) from exc
    eff = await c.runtime.effective()
    user, created = await get_or_create(tg, c.tokens, eff.welcome_tokens)
    if user.is_blocked:
        raise ApiError("user_blocked", "Аккаунт ограничен администрацией", 403)
    token, exp = issue_session(user.id, s.jwt_secret, s.jwt_ttl_sec)
    return {"token": token, "expires_at": exp, "created": created}


@router.post("/auth/dev", tags=["auth"], include_in_schema=False)
async def auth_dev(c=Depends(container)):
    """Local development only: DEBUG=true + DEV_USER_ID + no BOT_TOKEN (refused at startup otherwise)."""
    s = c.settings
    if not (s.debug and s.dev_user_id and not s.bot_token):
        raise ApiError("not_found", "Not found", 404)
    from ...core.telegram_auth import TgUser
    eff = await c.runtime.effective()
    await get_or_create(TgUser(id=s.dev_user_id, first_name="Dev", last_name=None, username="dev", language="ru",
                               photo_url=None, start_param=None, auth_date=0), c.tokens, eff.welcome_tokens)
    token, exp = issue_session(s.dev_user_id, s.jwt_secret or "dev-only-secret-" + "x" * 32, s.jwt_ttl_sec)
    return {"token": token, "expires_at": exp, "created": False}


# ------------------------------------------------------------------ users
async def me_view(c, p: Principal) -> dict:
    u = p.user
    async with session_scope() as s:
        acc = await s.get(BrokerAccount, (u.id, "binodex"))
        st = await s.get(UserSettings, u.id)
    eff = await c.runtime.effective()
    access = await access_of(c, p)
    return {
        "access": {"granted": access.granted, "reason": access.reason, "message": access.message,
                   "ref_link": c.settings.binodex_ref_link or None,
                   "required": c.settings.access_requires_referral and not c.settings.mock_mode},
        "id": u.id, "username": u.username, "first_name": u.first_name, "photo_url": u.photo_url,
        "registered_at": u.created_at.isoformat(), "role": p.role, "kill_switch": u.kill_switch,
        "tokens": await c.tokens.balance(u.id), "ref_code": u.ref_code,
        "broker": {"linked": acc is not None, "status": acc.status if acc else None,
                   "method": acc.link_method if acc else None},
        "settings": {"notifications": st.notifications if st else True,
                     "signal_alerts": st.signal_alerts if st else False, "language": st.language if st else "ru"},
        "app": {"name": c.settings.app_name, "mode": c.mode, "accounts": sorted(c.adapters),
                "support": c.settings.support_username, "features": eff.to_public()},
    }


@router.get("/users/me", tags=["users"])
async def me(p: Principal = Depends(current_user), c=Depends(container)):
    return await me_view(c, p)


class SettingsPatch(BaseModel):
    notifications: bool | None = None
    signal_alerts: bool | None = None
    language: Literal["ru", "en", "uk", "es"] | None = None


@router.patch("/users/me/settings", tags=["users"])
async def patch_settings(body: SettingsPatch, p: Principal = Depends(current_user), c=Depends(container)):
    async with session_scope() as s:
        st = await s.get(UserSettings, p.user.id)
        if st is None:
            st = UserSettings(user_id=p.user.id)
            s.add(st)
        for k, v in body.model_dump(exclude_none=True).items():
            setattr(st, k, v)
    return await me_view(c, p)


class KillSwitch(BaseModel):
    on: bool


@router.post("/users/me/kill-switch", tags=["users"])
async def kill_switch(body: KillSwitch, p: Principal = Depends(current_user)):
    """Personal kill switch: stops every running auto-trade session of the user and blocks new ones."""
    stopped = await session_svc.kill_user(p.user.id, body.on)
    return {"kill_switch": body.on, "sessions_stopping": stopped}


# ------------------------------------------------------------------ tokens
@router.get("/tokens", tags=["tokens"])
async def tokens(p: Principal = Depends(member), c=Depends(container),
                 kind: str | None = None, limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0)):
    q = select(TokenLedger).where(TokenLedger.user_id == p.user.id)
    if kind:
        q = q.where(TokenLedger.kind == kind)
    async with session_scope() as s:
        rows = (await s.execute(q.order_by(TokenLedger.id.desc()).limit(limit).offset(offset))).scalars().all()
        total = (await s.execute(select(func.count()).select_from(TokenLedger)
                                 .where(TokenLedger.user_id == p.user.id))).scalar_one()
    eff = await c.runtime.effective()
    return {"balance": await c.tokens.balance(p.user.id), "total": total,
            "prices": {"signal": eff.signal_token_cost, "auto_trade_session": eff.auto_trade_token_cost},
            "deposit": {"tiers": deposit_tiers_view(c.settings), "flat_bonus": eff.deposit_bonus_tokens},
            "items": [{"id": r.id, "delta": r.delta, "balance_after": r.balance_after, "kind": r.kind,
                       "reason": r.reason, "at": r.created_at.isoformat()} for r in rows]}


# ------------------------------------------------------------------ referrals
@router.get("/referrals", tags=["referrals"])
async def referrals(request: Request, p: Principal = Depends(member), c=Depends(container)):
    eff = await c.runtime.effective()
    data = await referral_svc.summary(p.user.id, getattr(request.app.state, "bot_username", None))
    return {**data, "enabled": eff.referral_enabled, "bonus": eff.referral_tokens,
            "condition": "Бонус начисляется, когда приглашённый подключит аккаунт Binodex"}


# ------------------------------------------------------------------ statistics
@router.get("/statistics", tags=["statistics"])
async def statistics(p: Principal = Depends(rate_limited("stats", "30/minute"))):
    return await stats_svc.user_stats(p.user.id)


@router.get("/statistics/sessions", tags=["statistics"])
async def statistics_sessions(p: Principal = Depends(member), limit: int = Query(30, ge=1, le=100)):
    return {"items": await stats_svc.sessions(p.user.id, limit)}


@router.get("/statistics/trades", tags=["statistics"])
async def statistics_trades(p: Principal = Depends(member), account: Literal["demo", "real", "mock"] | None = None,
                            limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0)):
    return {"items": await stats_svc.trades(p.user.id, account, limit, offset)}


# ------------------------------------------------------------------ activity ticker
@router.get("/activity", tags=["activity"])
async def activity(p: Principal = Depends(member), c=Depends(container)):
    return {"items": await activity_feed(20, with_demo=c.settings.mock_mode or c.settings.ticker_examples)}


# ------------------------------------------------------------------ managed trading consent
class ManagedConsentBody(BaseModel):
    demo: bool
    real: bool
    max_stake: Decimal = Field(gt=0)


@router.get("/users/me/managed", tags=["users"])
async def get_managed(p: Principal = Depends(member), c=Depends(container)):
    from ...services import managed as managed_svc
    return await managed_svc.get_consent(c, p.user.id)


@router.put("/users/me/managed", tags=["users"])
async def put_managed(body: ManagedConsentBody, p: Principal = Depends(member), c=Depends(container)):
    from ...services import managed as managed_svc
    try:
        return await managed_svc.set_consent(c, p.user.id, demo=body.demo, real=body.real, max_stake=body.max_stake)
    except managed_svc.ManagedError as exc:
        raise ApiError(exc.code, exc.message, exc.status) from exc
