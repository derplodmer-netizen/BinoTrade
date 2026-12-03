"""/broker — linking the Binodex account (e-mail OTP and OAuth), balances, payments widget, demo top-up,
REAL-account terms, deposit confirmation. Tokens never leave the server."""
from __future__ import annotations

import hashlib
import html
import logging
import secrets
from datetime import timedelta
from decimal import Decimal
from typing import Literal
from urllib.parse import urlencode, urlsplit

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field
from sqlalchemy import select

from ...brokers.binodex.accounts import mask_email
from ...brokers.binodex.errors import BinoDexApiError
from ...core.db import session_scope
from ...models import BrokerSession, utcnow
from ...services.misc import confirm_deposit
from ...services.referrals import reward_on_broker_link
from ...services.users import add_activity
from ..deps import (
    ApiError,
    Principal,
    client_ip,
    container,
    current_user,
    ip_rate_limit,
    member,
    rate_limited,
)

log = logging.getLogger("api.broker")
router = APIRouter(prefix="/broker", tags=["broker"])
OAUTH_TTL = timedelta(minutes=10)


def _accounts(c):
    if c.accounts is None:
        raise ApiError("bdx_not_configured",
                       "Binodex не настроен на сервере" if not c.settings.mock_mode else "В MOCK MODE Binodex не используется",
                       503)
    return c.accounts


@router.get("/status")
async def broker_status(p: Principal = Depends(current_user), c=Depends(container)):
    """Linked account summary (masked e-mail, status, restrictions). No tokens."""
    if c.settings.mock_mode:
        return {"broker": "mock", "linked": True, "status": "active", "mock": True,
                "accounts": sorted(c.adapters)}
    if c.accounts is None:
        return {"broker": "binodex", "linked": False, "configured": False, "accounts": []}
    st = (await c.accounts.status(p.user.id)).to_dict()
    eff = await c.runtime.effective()
    return {"broker": "binodex", "configured": True, **st, "accounts": sorted(c.adapters),
            "oauth_available": bool(c.settings.binodex_oauth_redirect_uri),
            # public values for the Pay SDK fallback iframe (client_id is the public id of the Broker client)
            "client_id": c.settings.binodex_client_id, "platform_url": c.settings.binodex_platform_url,
            "real_available": "real" in c.adapters and eff.real_trading_enabled and c.settings.real_allowed(p.user.id)}


class SendCode(BaseModel):
    email: str = Field(max_length=254)


@router.post("/binodex/send-code")
async def send_code(body: SendCode, request: Request, p: Principal = Depends(rate_limited("bdx_code", "5/minute", gated=False)),
                    c=Depends(container)):
    await _accounts(c).send_code(body.email, client_ip(request))
    async with session_scope() as s:
        s.add(BrokerSession(user_id=p.user.id, method="otp", email_masked=mask_email(body.email.strip().lower())))
    return {"sent": True}


class Link(BaseModel):
    email: str = Field(max_length=254)
    code: str = Field(max_length=16)


async def _after_link(c, user_id: int) -> None:
    eff = await c.runtime.effective()
    await reward_on_broker_link(c.tokens, user_id, eff.referral_tokens, eff.referral_enabled)
    await add_activity("broker", "{who} подключил Binodex", user_id=user_id)


@router.post("/binodex/link")
async def link(body: Link, request: Request, p: Principal = Depends(rate_limited("bdx_link", "10/minute", gated=False)),
               c=Depends(container)):
    acc = await _accounts(c).link(p.user.id, body.email, body.code, client_ip(request))
    async with session_scope() as s:
        row = (await s.execute(select(BrokerSession).where(BrokerSession.user_id == p.user.id,
                                                           BrokerSession.method == "otp",
                                                           BrokerSession.status == "started")
                               .order_by(BrokerSession.id.desc()).limit(1))).scalar()
        if row:
            row.status, row.finished_at = "linked", utcnow()
    await _after_link(c, p.user.id)
    return acc.to_dict()


@router.get("/binodex/oauth/start")
async def oauth_start(p: Principal = Depends(rate_limited("bdx_oauth", "10/minute", gated=False)), c=Depends(container)):
    """Authorize URL for "Войти через Binodex". `state` is random, stored hashed, bound to this user, 10 min."""
    _accounts(c)
    redirect = c.settings.binodex_oauth_redirect_uri
    if not redirect:
        raise ApiError("oauth_unavailable", "Вход через Binodex не настроен", 503)
    state = secrets.token_urlsafe(32)
    async with session_scope() as s:
        s.add(BrokerSession(user_id=p.user.id, method="oauth", state_hash=hashlib.sha256(state.encode()).hexdigest()))
    params = {"client_id": c.settings.binodex_client_id, "redirect_uri": redirect, "state": state}
    return {"url": f"{c.settings.binodex_platform_url.rstrip('/')}/oauth/authorize?{urlencode(params)}",
            "expires_in": int(OAUTH_TTL.total_seconds())}


def _page(title: str, text: str, bot: str | None) -> HTMLResponse:
    back = f'<p><a href="https://t.me/{html.escape(bot)}">Вернуться в Telegram</a></p>' if bot else ""
    return HTMLResponse(f"""<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport"
content="width=device-width,initial-scale=1"><title>{html.escape(title)}</title><style>body{{background:#0e0f11;color:#eee;
font:16px system-ui;display:flex;min-height:100vh;align-items:center;justify-content:center;margin:0}}main{{max-width:420px;
padding:32px;text-align:center}}h1{{font-size:20px}}a{{color:#e8873a}}</style><main><h1>{html.escape(title)}</h1>
<p>{html.escape(text)}</p>{back}</main></html>""", headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})


@router.get("/binodex/oauth/callback", include_in_schema=False)
async def oauth_callback(request: Request, code: str = Query("", max_length=512), state: str = Query("", max_length=128),
                         c=Depends(container)):
    await ip_rate_limit(request, "oauth_cb", 20, 60)
    bot = getattr(request.app.state, "bot_username", None)
    if not code or not state:
        return _page("Вход не выполнен", "Binodex не вернул код входа. Попробуй ещё раз из приложения.", bot)
    digest = hashlib.sha256(state.encode()).hexdigest()
    async with session_scope() as s:
        row = (await s.execute(select(BrokerSession).where(BrokerSession.state_hash == digest)
                               .with_for_update())).scalar()
        if row is None or row.status != "started" or utcnow() - row.created_at > OAUTH_TTL:
            if row is not None and row.status == "started":
                row.status = "expired"
            return _page("Ссылка устарела", "Начни вход заново в приложении BinoTrade.", bot)
        row.status = "used"
        user_id = row.user_id
    try:
        await _accounts(c).link_oauth(user_id, code, c.settings.binodex_oauth_redirect_uri)
    except Exception as exc:
        msg = getattr(exc, "message", "Не удалось подключить аккаунт")
        async with session_scope() as s:
            r = (await s.execute(select(BrokerSession).where(BrokerSession.state_hash == digest))).scalar()
            r.status, r.error, r.finished_at = "failed", str(getattr(exc, "code", "error"))[:64], utcnow()
        return _page("Не удалось подключить Binodex", msg, bot)
    async with session_scope() as s:
        r = (await s.execute(select(BrokerSession).where(BrokerSession.state_hash == digest))).scalar()
        r.status, r.finished_at = "linked", utcnow()
    await _after_link(c, user_id)
    return _page("Binodex подключён", "Можно вернуться в Telegram и продолжить в BinoTrade.", bot)


@router.post("/binodex/unlink")
async def unlink(p: Principal = Depends(current_user), c=Depends(container)):
    from ...services.sessions import kill_user
    await kill_user(p.user.id, False)          # running sessions on this account stop by themselves
    await _accounts(c).unlink(p.user.id)
    return {"linked": False}


@router.get("/balance")
async def balance(p: Principal = Depends(rate_limited("balance", "30/minute")), c=Depends(container)):
    if c.settings.mock_mode:
        bal = await c.adapters["mock"].balance(p.user.id)
        return {"mock": {"available": str(bal)}, "is_mock": True}
    b = await _accounts(c).balances(p.user.id)
    return {"demo": {k: str(Decimal(str(v))) for k, v in b["demo"].items()},
            "real": {k: str(Decimal(str(v))) for k, v in b["real"].items()},
            "min_trade_amount": str(Decimal(str(b["min_trade_amount"]))), "level": b["level"]}


class WidgetBody(BaseModel):
    mode: Literal["deposit", "withdraw"]


@router.post("/binodex/widget-session")
async def widget_session(body: WidgetBody, request: Request, p: Principal = Depends(rate_limited("widget", "20/minute")),
                         c=Depends(container)):
    """One-time pay session (60 s), Binodex response relayed unchanged (Pay SDK reads extra fields)."""
    acc = _accounts(c)
    # The session is bound to the page origin (Binodex answers ORIGIN_MISMATCH otherwise). Prefer the browser's own
    # Origin when it is one of ours (single-service deploy: the page and the API share the Railway domain).
    allowed = list(c.settings.cors_list)
    page = (request.headers.get("origin") or "").rstrip("/")
    host_origin = f"https://{request.headers.get('host', '')}".rstrip("/")
    origin = page if page and (page in allowed or page == host_origin) else (allowed[0] if allowed else None)
    if not origin:
        raise ApiError("webapp_url_missing", "WEBAPP_URL не задан на сервере", 503)
    token = await acc.access_token(p.user.id)
    try:
        return await c.binodex_client.create_widget_session(token, body.mode, origin, client_ip(request))
    except BinoDexApiError as exc:
        log.warning("binodex widget session failed: status=%s origin=%s message=%s", exc.status, origin, exc.message)
        text = exc.message or "Binodex не создал платёжную сессию"
        if "origin" in text.lower():
            text = (f"Домен приложения {origin} не добавлен в origins клиента Broker API. "
                    "Добавь его в кабинете Binodex и попробуй снова.")
        raise ApiError("widget_failed", text, 502) from exc


@router.post("/binodex/demo-topup")
async def demo_topup(p: Principal = Depends(rate_limited("topup", "5/minute")), c=Depends(container)):
    acc = _accounts(c)
    token = await acc.access_token(p.user.id)
    try:
        data = await c.binodex_client.demo_topup(token)
    except BinoDexApiError as exc:
        details = exc.details if isinstance(exc.details, dict) else {}
        return {"ok": False, "code": details.get("code") or str(exc.status), "retry_after": details.get("retry_after"),
                "message": exc.message}
    return {"ok": True, "credited": data.get("credited"), "demo": data.get("demo")}


class DepositConfirm(BaseModel):
    payment_id: int = Field(gt=0)


@router.post("/binodex/deposit-confirm")
async def deposit_confirm(body: DepositConfirm, p: Principal = Depends(rate_limited("deposit", "10/minute")),
                          c=Depends(container)):
    """Called after the Pay SDK reports deposit.credited. The event is only a hint: the payment is read from Binodex."""
    return await confirm_deposit(c, p.user.id, body.payment_id)


# ------------------------------------------------------------------ REAL account terms (ported from Kairo)
def _guard(c):
    if c.guard is None:
        raise ApiError("real_unavailable", "Реальный счёт недоступен", 503)
    return c.guard


@router.get("/binodex/real")
async def real_status(p: Principal = Depends(member), c=Depends(container)):
    g = _guard(c)
    eff = await c.runtime.effective()
    return {"enabled": eff.real_trading_enabled and "real" in c.adapters, "allowed": c.settings.real_allowed(p.user.id),
            "accepted": await g.accepted(p.user.id), "limits": await g.limits(p.user.id),
            "loss_today": (await g.loss_today_cents(p.user.id)) / 100}


class RealAccept(BaseModel):
    accept: Literal[True]
    understood_risk: Literal[True]


@router.post("/binodex/real/accept")
async def real_accept(body: RealAccept, p: Principal = Depends(member), c=Depends(container)):
    g = _guard(c)
    if not c.settings.real_allowed(p.user.id):
        raise ApiError("real_not_allowed", "Торговля на реальном счёте вам пока недоступна", 403)
    return {"accepted": True, "terms": await g.accept(p.user.id)}


@router.post("/binodex/real/revoke")
async def real_revoke(p: Principal = Depends(member), c=Depends(container)):
    await _guard(c).revoke(p.user.id)
    return {"accepted": False}


class RealLimit(BaseModel):
    daily_loss: float | None = Field(default=None, ge=0, le=1_000_000)


@router.post("/binodex/real/limit")
async def real_limit(body: RealLimit, p: Principal = Depends(member), c=Depends(container)):
    g = _guard(c)
    await g.set_user_loss_limit(p.user.id, body.daily_loss)
    return {"limits": await g.limits(p.user.id)}


def _origin(url: str) -> str:
    u = urlsplit(url)
    return f"{u.scheme}://{u.netloc}"
