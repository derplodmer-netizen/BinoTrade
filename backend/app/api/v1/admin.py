"""/admin — Admin Dashboard API. Every route checks a permission on the server and every change is audited
(who, what, when, before, after, reason). No route can trade for a user or loosen environment limits."""
from __future__ import annotations

from decimal import Decimal
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select

from ...admin.permissions import PERMISSIONS, can, grantable, setting_permission
from ...core.db import ping, session_scope
from ...core.runtime_rules import EDITABLE, SettingError
from ...models import (AdminAuditLog, BrokerAccount, Course, EducationCategory, Lesson, Referral, SystemSetting,
                       TokenLedger, Trade, TradeSession, User, UserRole, utcnow)
from ...services import stats as stats_svc
from ...services.education import youtube_id
from ...services.runtime import write_audit
from ...services.sessions import kill_user, session_view
from ...tokens.service import InsufficientTokens, TokenRuleError
from ...trading.ports import ACTIVE
from ..deps import ApiError, Principal, container, require

router = APIRouter(prefix="/admin", tags=["admin"])


def _reason(reason: str | None, required: bool = True) -> str | None:
    if required and not (reason and reason.strip()):
        raise ApiError("reason_required", "Укажи причину изменения")
    return reason.strip()[:1000] if reason else None


@router.get("/me")
async def admin_me(p: Principal = Depends(require("users.read"))):
    return {"user_id": p.user.id, "role": p.role, "permissions": sorted(k for k in PERMISSIONS if can(p.role, k))}


@router.get("/overview")
async def overview(p: Principal = Depends(require("users.read")), c=Depends(container)):
    day = utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    async with session_scope() as s:
        users = (await s.execute(select(func.count()).select_from(User))).scalar_one()
        new_today = (await s.execute(select(func.count()).select_from(User).where(User.created_at >= day))).scalar_one()
        linked = (await s.execute(select(func.count()).select_from(BrokerAccount))).scalar_one()
        active = (await s.execute(select(func.count()).select_from(TradeSession)
                                  .where(TradeSession.status.in_(ACTIVE)))).scalar_one()
        by_acc = dict((await s.execute(select(Trade.account, func.count()).where(Trade.opened_at >= day)
                                       .group_by(Trade.account))).all())
        issued = (await s.execute(select(func.coalesce(func.sum(TokenLedger.delta), 0))
                                  .where(TokenLedger.delta > 0))).scalar_one()
        spent = (await s.execute(select(func.coalesce(func.sum(TokenLedger.delta), 0))
                                 .where(TokenLedger.kind == "spend"))).scalar_one()
    eff = await c.runtime.effective()
    return {"users": users, "new_today": new_today, "broker_linked": linked, "active_sessions": active,
            "trades_today": {k: int(v) for k, v in by_acc.items()}, "tokens_issued": int(issued),
            "tokens_spent": -int(spent), "kill_switch": eff.global_kill_switch, "mode": c.mode,
            "auto_trading": eff.auto_trading_enabled, "real_trading": eff.real_trading_enabled}


# ------------------------------------------------------------------ users
def _user_row(u: User, tokens: int | None = None, linked: bool | None = None, binodex_id: int | None = None) -> dict:
    return {"id": u.id, "username": u.username, "first_name": u.first_name, "registered_at": u.created_at.isoformat(),
            "last_seen_at": u.last_seen_at.isoformat() if u.last_seen_at else None, "blocked": u.is_blocked,
            "kill_switch": u.kill_switch, "tokens": tokens, "broker_linked": linked, "binodex_id": binodex_id}


def _users_query(q: str | None):
    from ...models import TokenBalance
    stmt = select(User, TokenBalance.balance, BrokerAccount.external_user_id, BrokerAccount.user_id).outerjoin(
        TokenBalance, TokenBalance.user_id == User.id).outerjoin(
        BrokerAccount, (BrokerAccount.user_id == User.id) & (BrokerAccount.broker == "binodex"))
    if q:
        q = q.strip().lstrip("@")
        conds = [User.username.ilike(f"%{q}%"), User.first_name.ilike(f"%{q}%")]
        if q.isdigit():
            conds += [User.id == int(q), BrokerAccount.external_user_id == int(q)]
        stmt = stmt.where(or_(*conds))
    return stmt


@router.get("/users")
async def users(p: Principal = Depends(require("users.read")), q: str | None = Query(None, max_length=64),
                limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0)):
    """Everyone who started the bot: Telegram id, @username, name, Binodex id, tokens; newest first."""
    stmt = _users_query(q)
    async with session_scope() as s:
        total = (await s.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one()
        rows = (await s.execute(stmt.order_by(User.created_at.desc()).limit(limit).offset(offset))).all()
    return {"total": total, "items": [_user_row(u, int(b or 0), acc is not None, ext) for u, b, ext, acc in rows]}


async def users_csv_bytes(q: str | None = None) -> tuple[bytes, int]:
    """Everyone who started the bot as a CSV (up to 20 000 rows), newest first; Excel-friendly UTF-8 with BOM."""
    import csv
    import io
    async with session_scope() as s:
        rows = (await s.execute(_users_query(q).order_by(User.created_at.desc()).limit(20000))).all()
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["telegram_id", "username", "first_name", "binodex_id", "registered_at", "last_seen_at", "tokens", "blocked"])
    for u, b, ext, _ in rows:
        w.writerow([u.id, u.username or "", u.first_name or "", ext or "", u.created_at.isoformat(),
                    u.last_seen_at.isoformat() if u.last_seen_at else "", int(b or 0), "yes" if u.is_blocked else ""])
    return ("\ufeff" + buf.getvalue()).encode("utf-8"), len(rows)


@router.get("/users.csv")
async def users_csv(p: Principal = Depends(require("users.read")), q: str | None = Query(None, max_length=64)):
    from fastapi.responses import Response
    data, n = await users_csv_bytes(q)
    await write_audit(p.user.id, p.role, "users.export", target_type="users", after={"rows": n})
    return Response(data, media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": "attachment; filename=binotrade-users.csv"})


@router.post("/users/export-to-chat")
async def users_export_to_chat(request: Request, p: Principal = Depends(require("users.read"))):
    """Send the CSV to the admin's own Telegram chat (a download inside the Mini App webview is unreliable)."""
    bots = getattr(request.app.state, "bots", None)
    bot = getattr(bots, "admin", None) or getattr(bots, "user", None)
    if bot is None:
        raise ApiError("bot_unavailable", "Бот сейчас недоступен", 503)
    from aiogram.types import BufferedInputFile
    data, n = await users_csv_bytes()
    try:
        await bot.send_document(p.user.id, BufferedInputFile(data, filename="binotrade-users.csv"),
                                caption=f"Пользователей: {n}")
    except Exception as exc:
        raise ApiError("send_failed", "Не удалось отправить файл: открой чат с ботом и нажми /start", 409) from exc
    await write_audit(p.user.id, p.role, "users.export", target_type="users", after={"rows": n}, via="miniapp")
    return {"sent": True, "rows": n}


@router.get("/users/{user_id}")
async def user_detail(user_id: int, p: Principal = Depends(require("users.read")), c=Depends(container)):
    async with session_scope() as s:
        u = await s.get(User, user_id)
        if u is None:
            raise ApiError("not_found", "Пользователь не найден", 404)
        acc = await s.get(BrokerAccount, (user_id, "binodex"))
        role = await s.get(UserRole, user_id)
    out = _user_row(u, await c.tokens.balance(user_id), acc is not None, acc.external_user_id if acc else None)
    out["role"] = "OWNER" if user_id == c.settings.owner_telegram_id else (role.role if role else "USER")
    out["block_reason"] = u.block_reason
    out["broker"] = None if acc is None else {
        "external_user_id": acc.external_user_id, "status": acc.status, "method": acc.link_method,
        "is_partner_client": acc.is_partner_client, "deposits_count": acc.deposits_count,
        "linked_at": acc.linked_at.isoformat()}
    out["stats"] = await stats_svc.user_stats(user_id)
    out["sessions"] = await stats_svc.sessions(user_id, 20)
    return out


class BlockBody(BaseModel):
    blocked: bool
    reason: str | None = Field(default=None, max_length=1000)


@router.post("/users/{user_id}/block")
async def block_user(user_id: int, body: BlockBody, p: Principal = Depends(require("users.block")), c=Depends(container)):
    if user_id == c.settings.owner_telegram_id:
        raise ApiError("forbidden", "Владельца нельзя заблокировать", 403)
    reason = _reason(body.reason)
    async with session_scope() as s:
        u = await s.get(User, user_id, with_for_update=True)
        if u is None:
            raise ApiError("not_found", "Пользователь не найден", 404)
        before = {"blocked": u.is_blocked}
        u.is_blocked, u.block_reason = body.blocked, reason if body.blocked else None
    if body.blocked:
        await kill_user(user_id, True)
    await write_audit(p.user.id, p.role, "user.block" if body.blocked else "user.unblock", target_type="user",
                      target_id=user_id, before=before, after={"blocked": body.blocked}, reason=reason)
    return {"blocked": body.blocked}


class KillBody(BaseModel):
    on: bool
    reason: str | None = Field(default=None, max_length=1000)


@router.post("/users/{user_id}/kill-switch")
async def user_kill(user_id: int, body: KillBody, p: Principal = Depends(require("users.kill_switch"))):
    reason = _reason(body.reason)
    n = await kill_user(user_id, body.on)
    await write_audit(p.user.id, p.role, "user.kill_switch", target_type="user", target_id=user_id,
                      after={"on": body.on, "sessions_stopping": n}, reason=reason)
    return {"kill_switch": body.on, "sessions_stopping": n}


# ------------------------------------------------------------------ tokens
class TokenOp(BaseModel):
    op: Literal["credit", "debit"]
    amount: int = Field(gt=0, le=1_000_000)
    reason: str = Field(min_length=3, max_length=500)
    request_key: str = Field(min_length=8, max_length=64)       # generated by the dashboard per form submit


@router.post("/users/{user_id}/tokens")
async def token_op(user_id: int, body: TokenOp, p: Principal = Depends(require("tokens.credit")), c=Depends(container)):
    if body.op == "debit" and not can(p.role, "tokens.debit"):
        raise ApiError("forbidden", "Недостаточно прав", 403)
    before = await c.tokens.balance(user_id)
    try:
        fn = c.tokens.admin_credit if body.op == "credit" else c.tokens.admin_debit
        res = await fn(p.user.id, user_id, body.amount, body.reason, body.request_key)
    except InsufficientTokens as exc:
        raise ApiError("no_tokens", f"У пользователя только {exc.balance} ток.", 409) from exc
    except TokenRuleError as exc:
        raise ApiError("bad_request", str(exc)) from exc
    if res.applied:
        await write_audit(p.user.id, p.role, f"tokens.{body.op}", target_type="user", target_id=user_id,
                          before={"balance": before}, after={"balance": res.balance, "amount": body.amount},
                          reason=body.reason)
    return {"applied": res.applied, "balance": res.balance}


class RefundBody(BaseModel):
    user_id: int
    amount: int = Field(gt=0, le=100_000)
    feature: Literal["signal", "auto_trade", "course"]
    ref: str = Field(min_length=1, max_length=64)
    reason: str = Field(min_length=3, max_length=500)


@router.post("/tokens/refund")
async def token_refund(body: RefundBody, p: Principal = Depends(require("tokens.refund")), c=Depends(container)):
    res = await c.tokens.refund(body.user_id, body.amount, body.feature, body.ref, body.reason)
    if res is None:
        raise ApiError("no_spend", "Списания с такой ссылкой нет", 404)
    if res.applied:
        await write_audit(p.user.id, p.role, "tokens.refund", target_type="user", target_id=body.user_id,
                          after={"amount": body.amount, "feature": body.feature, "ref": body.ref}, reason=body.reason)
    return {"applied": res.applied, "balance": res.balance}


@router.get("/tokens/ledger")
async def token_ledger(p: Principal = Depends(require("tokens.read")), user_id: int | None = None,
                       kind: str | None = None, limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0)):
    q = select(TokenLedger)
    if user_id:
        q = q.where(TokenLedger.user_id == user_id)
    if kind:
        q = q.where(TokenLedger.kind == kind)
    async with session_scope() as s:
        rows = (await s.execute(q.order_by(TokenLedger.id.desc()).limit(limit).offset(offset))).scalars().all()
    return {"items": [{"id": r.id, "user_id": r.user_id, "delta": r.delta, "balance_after": r.balance_after,
                       "kind": r.kind, "reason": r.reason, "actor_id": r.actor_id, "at": r.created_at.isoformat()}
                      for r in rows]}


# ------------------------------------------------------------------ settings (trading, risk, tokens, referrals)
@router.get("/settings")
async def get_settings(p: Principal = Depends(require("trading.read")), c=Depends(container)):
    env = c.settings
    ceilings = {"auto_trading_enabled": env.auto_trading_enabled,
                "real_trading_enabled": env.real_trading_enabled and env.binodex_real_trading and not env.mock_mode,
                "signal_mode_enabled": env.signal_mode_enabled, "max_stake": str(env.max_stake),
                "max_session_loss": str(env.max_session_loss), "max_daily_loss": str(env.max_daily_loss),
                "max_balance_share": str(env.max_balance_share), "max_trades_per_session": env.max_trades_per_session,
                "max_session_duration": env.max_session_duration, "allowed_expiries": env.expiries}
    return {"effective": (await c.runtime.effective()).to_public(), "overrides": await c.runtime.overrides(),
            "env_ceilings": ceilings, "editable": list(EDITABLE)}


class SettingBody(BaseModel):
    value: Any
    reason: str | None = Field(default=None, max_length=1000)


@router.put("/settings/{key}")
async def put_setting(key: str, body: SettingBody, p: Principal = Depends(require("trading.settings")),
                      c=Depends(container)):
    if not can(p.role, setting_permission(key)):
        raise ApiError("forbidden", "Недостаточно прав для этой настройки", 403)
    reason = _reason(body.reason, required=key in ("global_kill_switch", "real_trading_enabled", "max_stake",
                                                   "max_daily_loss", "auto_trading_enabled"))
    try:
        stored = await c.runtime.set(key, body.value, actor_id=p.user.id, actor_role=p.role, reason=reason)
    except SettingError as exc:
        raise ApiError("bad_setting", str(exc)) from exc
    if key == "global_kill_switch" and stored is True:
        await _stop_all(f"Глобальный стоп: {reason}")
    return {"key": key, "value": stored, "effective": (await c.runtime.effective()).to_public()}


@router.delete("/settings/{key}")
async def reset_setting(key: str, reason: str = Query(..., min_length=3, max_length=500),
                        p: Principal = Depends(require("trading.settings")), c=Depends(container)):
    if key not in EDITABLE or not can(p.role, setting_permission(key)):
        raise ApiError("forbidden", "Эту настройку нельзя сбросить", 403)
    await c.runtime.reset(key, actor_id=p.user.id, actor_role=p.role, reason=reason)
    return {"effective": (await c.runtime.effective()).to_public()}


async def _stop_all(why: str) -> int:
    async with session_scope() as s:
        rows = (await s.execute(select(TradeSession).where(TradeSession.status == "running"))).scalars().all()
        for sess in rows:
            sess.status = "stopping"
            sess.events = list(sess.events or []) + [{"ts": utcnow().timestamp(), "type": "stop_requested", "text": why}]
        return len(rows)


class GlobalKill(BaseModel):
    on: bool
    reason: str = Field(min_length=3, max_length=1000)


@router.post("/kill-switch")
async def global_kill(body: GlobalKill, p: Principal = Depends(require("trading.kill_switch")), c=Depends(container)):
    await c.runtime.set("global_kill_switch", body.on, actor_id=p.user.id, actor_role=p.role, reason=body.reason)
    n = await _stop_all(f"Глобальный стоп: {body.reason}") if body.on else 0
    return {"global_kill_switch": body.on, "sessions_stopping": n}


@router.get("/sessions")
async def sessions(p: Principal = Depends(require("trading.read")), status: Literal["active", "all"] = "active",
                   limit: int = Query(50, ge=1, le=200)):
    q = select(TradeSession)
    if status == "active":
        q = q.where(TradeSession.status.in_(ACTIVE))
    async with session_scope() as s:
        rows = (await s.execute(q.order_by(TradeSession.id.desc()).limit(limit))).scalars().all()
    return {"items": [{**session_view(r), "user_id": r.user_id} for r in rows]}


# ------------------------------------------------------------------ roles
@router.get("/roles")
async def roles(p: Principal = Depends(require("roles.manage")), c=Depends(container)):
    async with session_scope() as s:
        rows = (await s.execute(select(UserRole))).scalars().all()
    return {"owner": c.settings.owner_telegram_id,
            "items": [{"user_id": r.user_id, "role": r.role, "granted_by": r.granted_by,
                       "granted_at": r.granted_at.isoformat()} for r in rows]}


class RoleBody(BaseModel):
    role: Literal["ADMIN", "SUPPORT", "USER"]
    reason: str = Field(min_length=3, max_length=500)


@router.put("/roles/{user_id}")
async def set_role(user_id: int, body: RoleBody, p: Principal = Depends(require("roles.manage")), c=Depends(container)):
    if not grantable(p.role, body.role) or user_id == c.settings.owner_telegram_id:
        raise ApiError("forbidden", "Эту роль нельзя назначить", 403)
    async with session_scope() as s:
        if await s.get(User, user_id) is None:
            raise ApiError("not_found", "Пользователь не найден — он должен хотя бы раз открыть приложение", 404)
        r = await s.get(UserRole, user_id)
        before = r.role if r else "USER"
        if body.role == "USER":
            if r:
                await s.delete(r)
        elif r is None:
            s.add(UserRole(user_id=user_id, role=body.role, granted_by=p.user.id))
        else:
            r.role, r.granted_by, r.granted_at = body.role, p.user.id, utcnow()
    await write_audit(p.user.id, p.role, "role.set", target_type="user", target_id=user_id,
                      before={"role": before}, after={"role": body.role}, reason=body.reason)
    return {"user_id": user_id, "role": body.role}


# ------------------------------------------------------------------ education CRUD
class CategoryBody(BaseModel):
    title: str = Field(min_length=1, max_length=128)
    sort: int = 100
    is_published: bool = False


class CourseBody(BaseModel):
    category_id: int
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=5000)
    cover_url: str | None = Field(default=None, max_length=1000, pattern=r"^https://")
    sort: int = 100
    token_cost: int = Field(default=0, ge=0, le=100_000)
    is_published: bool = False


class LessonBody(BaseModel):
    course_id: int
    title: str = Field(min_length=1, max_length=200)
    body: str = Field(default="", max_length=100_000)
    youtube: str | None = Field(default=None, max_length=300)
    video_url: str | None = Field(default=None, max_length=1000, pattern=r"^https://")
    images: list[str] = Field(default_factory=list, max_length=20)
    sort: int = 100
    is_published: bool = False


EDU = {"categories": (EducationCategory, CategoryBody), "courses": (Course, CourseBody), "lessons": (Lesson, LessonBody)}


def _edu_row(obj) -> dict:
    d = {k: getattr(obj, k) for k in obj.__table__.columns.keys()}
    return {k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in d.items()}


@router.get("/education/{kind}")
async def edu_list(kind: Literal["categories", "courses", "lessons"], parent_id: int | None = None,
                   p: Principal = Depends(require("education.edit"))):
    model, _ = EDU[kind]
    q = select(model).where(model.deleted_at.is_(None))
    if parent_id is not None and kind == "courses":
        q = q.where(Course.category_id == parent_id)
    if parent_id is not None and kind == "lessons":
        q = q.where(Lesson.course_id == parent_id)
    async with session_scope() as s:
        rows = (await s.execute(q.order_by(model.sort, model.id))).scalars().all()
    return {"items": [_edu_row(r) for r in rows]}


def _edu_values(kind: str, data: dict) -> dict:
    if kind == "lessons":
        data["youtube_id"] = youtube_id(data.pop("youtube", None))
        for url in data.get("images", []):
            if not str(url).startswith("https://"):
                raise ApiError("bad_image", "Изображения — только https-ссылки")
    return data


@router.post("/education/{kind}")
async def edu_create(kind: Literal["categories", "courses", "lessons"], body: dict,
                     p: Principal = Depends(require("education.edit"))):
    model, schema = EDU[kind]
    data = _edu_values(kind, schema(**body).model_dump())
    async with session_scope() as s:
        obj = model(**data)
        s.add(obj)
        await s.flush()
        row = _edu_row(obj)
    await write_audit(p.user.id, p.role, f"education.{kind}.create", target_type=kind, target_id=row["id"], after=row)
    return row


@router.put("/education/{kind}/{obj_id}")
async def edu_update(kind: Literal["categories", "courses", "lessons"], obj_id: int, body: dict,
                     p: Principal = Depends(require("education.edit"))):
    model, schema = EDU[kind]
    data = _edu_values(kind, schema(**body).model_dump())
    async with session_scope() as s:
        obj = await s.get(model, obj_id, with_for_update=True)
        if obj is None or obj.deleted_at:
            raise ApiError("not_found", "Не найдено", 404)
        before = _edu_row(obj)
        for k, v in data.items():
            setattr(obj, k, v)
        await s.flush()
        after = _edu_row(obj)
    await write_audit(p.user.id, p.role, f"education.{kind}.update", target_type=kind, target_id=obj_id,
                      before=before, after=after)
    return after


@router.delete("/education/{kind}/{obj_id}")
async def edu_delete(kind: Literal["categories", "courses", "lessons"], obj_id: int,
                     p: Principal = Depends(require("education.edit"))):
    model, _ = EDU[kind]
    async with session_scope() as s:
        obj = await s.get(model, obj_id, with_for_update=True)
        if obj is None or obj.deleted_at:
            raise ApiError("not_found", "Не найдено", 404)
        obj.deleted_at, obj.is_published = utcnow(), False
    await write_audit(p.user.id, p.role, f"education.{kind}.delete", target_type=kind, target_id=obj_id)
    return {"deleted": True}


class OrderBody(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=500)


@router.post("/education/{kind}/reorder")
async def edu_reorder(kind: Literal["categories", "courses", "lessons"], body: OrderBody,
                      p: Principal = Depends(require("education.edit"))):
    model, _ = EDU[kind]
    async with session_scope() as s:
        for i, oid in enumerate(body.ids):
            obj = await s.get(model, oid)
            if obj is not None:
                obj.sort = (i + 1) * 10
    await write_audit(p.user.id, p.role, f"education.{kind}.reorder", target_type=kind, after={"ids": body.ids})
    return {"ok": True}


# ------------------------------------------------------------------ system, audit, partner
@router.get("/system")
async def system(p: Principal = Depends(require("system.read")), c=Depends(container)):
    import time as _t
    out: dict = {"mode": c.mode, "app": c.settings.app_name}
    try:
        out["database"] = {"ok": await ping()}
    except Exception as exc:
        out["database"] = {"ok": False, "error": type(exc).__name__}
    redis = getattr(c, "redis", None)
    if redis is not None:
        try:
            out["redis"] = {"ok": bool(await redis.ping())}
        except Exception as exc:
            out["redis"] = {"ok": False, "error": type(exc).__name__}
    else:
        out["redis"] = {"ok": None, "note": "REDIS_URL не задан (необязательно)"}
    async with session_scope() as s:
        hb = await s.get(SystemSetting, "_worker_heartbeat")
    beat = (hb.value or {}).get("v") if hb else None
    out["worker"] = {"last_heartbeat": beat, "alive": bool(beat and _t.time() - beat.get("ts", 0) < 30),
                     "running_sessions": beat.get("sessions") if beat else None}
    if c.catalog is not None:
        out["binodex"] = {"catalog_fresh": c.catalog.fresh, "pairs": len(c.catalog.all()),
                          "last_error": c.catalog.last_error, "real_adapter": "real" in c.adapters,
                          "partner_api": c.partner is not None}
    if can(p.role, "system.env"):
        s = c.settings
        out["env"] = {k: bool(getattr(s, k)) for k in (
            "bot_token", "admin_bot_token", "webapp_url", "webhook_url", "webhook_secret", "jwt_secret",
            "binodex_client_id", "binodex_client_secret", "binodex_token_key", "app_encryption_key",
            "binodex_partner_api_key", "binodex_partner_code", "binodex_oauth_redirect_uri", "redis_url")}
        out["env"].update({"owner_telegram_id": bool(s.owner_telegram_id), "debug": s.debug, "mock_mode": s.mock_mode,
                           "binodex_real_trading": s.binodex_real_trading,
                           "real_trading_enabled": s.real_trading_enabled,
                           "problems": s.production_problems()})
    return out


@router.get("/audit")
async def audit(p: Principal = Depends(require("audit.read")), actor_id: int | None = None,
                action: str | None = None, limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0)):
    q = select(AdminAuditLog)
    if actor_id:
        q = q.where(AdminAuditLog.actor_id == actor_id)
    if action:
        q = q.where(AdminAuditLog.action.like(f"{action}%"))
    async with session_scope() as s:
        rows = (await s.execute(q.order_by(AdminAuditLog.id.desc()).limit(limit).offset(offset))).scalars().all()
    return {"items": [{"id": r.id, "actor_id": r.actor_id, "actor_role": r.actor_role, "action": r.action,
                       "target_type": r.target_type, "target_id": r.target_id, "before": r.before, "after": r.after,
                       "reason": r.reason, "via": r.via, "at": r.created_at.isoformat()} for r in rows]}


@router.get("/referrals")
async def referral_stats(p: Principal = Depends(require("users.read"))):
    async with session_scope() as s:
        total = (await s.execute(select(func.count()).select_from(Referral))).scalar_one()
        rewarded = (await s.execute(select(func.count()).select_from(Referral)
                                    .where(Referral.status == "rewarded"))).scalar_one()
        top = (await s.execute(select(Referral.referrer_id, func.count()).group_by(Referral.referrer_id)
                               .order_by(func.count().desc()).limit(10))).all()
    return {"total": total, "rewarded": rewarded, "top": [{"user_id": u, "invited": n} for u, n in top]}


@router.get("/partner/stats")
async def partner_stats(p: Principal = Depends(require("partner.read")), c=Depends(container)):
    if c.partner is None:
        raise ApiError("partner_unavailable", "BINODEX_PARTNER_API_KEY не задан", 503)
    return {"overall": await c.partner.stats_overall(), "today": await c.partner.stats_today()}


@router.get("/users/{user_id}/positions")
async def user_positions(user_id: int, p: Principal = Depends(require("support.positions")), c=Depends(container)):
    if c.partner is None:
        raise ApiError("partner_unavailable", "BINODEX_PARTNER_API_KEY не задан", 503)
    async with session_scope() as s:
        acc = await s.get(BrokerAccount, (user_id, "binodex"))
    if acc is None:
        raise ApiError("not_linked", "У пользователя не подключён Binodex", 404)
    data = await c.partner.positions(acc.external_user_id)
    await write_audit(p.user.id, p.role, "support.positions.view", target_type="user", target_id=user_id, reason=None)
    return {"positions": data, "attributed": data is not None}


# ------------------------------------------------------------------ managed trading (experienced trader)
class ManagedTradeBody(BaseModel):
    user_id: int
    account: Literal["demo", "real"]
    asset_id: int
    direction: Literal["up", "down"]
    stake: Decimal = Field(gt=0)
    expiry_sec: int


@router.get("/admin/managed/users", tags=["admin"])
async def managed_users(p: Principal = Depends(require("managed.trade")), c=Depends(container)):
    from ...services import managed as managed_svc
    return {"items": await managed_svc.consenting_users(c)}


@router.post("/admin/managed/trade", tags=["admin"])
async def managed_trade(body: ManagedTradeBody, p: Principal = Depends(require("managed.trade")),
                        c=Depends(container)):
    from ...services import managed as managed_svc
    try:
        return await managed_svc.place(c, p.user.id, p.role, user_id=body.user_id, account=body.account,
                                       asset_id=body.asset_id, direction=body.direction, stake=body.stake,
                                       expiry_sec=body.expiry_sec)
    except managed_svc.ManagedError as exc:
        raise ApiError(exc.code, exc.message, exc.status) from exc


@router.get("/admin/managed/orders", tags=["admin"])
async def managed_orders(user_id: int | None = None, p: Principal = Depends(require("managed.trade"))):
    from ...services import managed as managed_svc
    return {"items": await managed_svc.orders(user_id)}
