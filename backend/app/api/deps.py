"""FastAPI dependencies: container, authentication, roles, rate limits, idempotency, error mapping."""
from __future__ import annotations

import hashlib
import json
import logging
import time
from collections import defaultdict, deque
from dataclasses import dataclass

from fastapi import Depends, Header, Request
from fastapi.responses import JSONResponse
from sqlalchemy.dialects.postgresql import insert as pg_insert

from ..admin.permissions import can
from ..core.db import session_scope
from ..core.telegram_auth import AuthError, read_session
from ..models import IdempotencyRecord, User
from ..services.users import role_of

log = logging.getLogger("api")


class ApiError(Exception):
    def __init__(self, code: str, message: str, status: int = 400, details=None) -> None:
        super().__init__(message)
        self.code, self.message, self.status, self.details = code, message, status, details


async def api_error_handler(_req: Request, exc: ApiError) -> JSONResponse:
    body = {"error": {"code": exc.code, "message": exc.message}}
    if exc.details:
        body["error"]["details"] = exc.details
    return JSONResponse(body, status_code=exc.status)


def domain_errors(app) -> None:
    """Map service exceptions (code, message, status) to the same JSON error shape."""
    from ..brokers.binodex.accounts import AccountError
    from ..services.education import EducationError
    from ..services.misc import DepositError
    from ..services.sessions import SessionError
    from ..services.signals import SignalError

    async def handler(_req: Request, exc):
        body = {"error": {"code": exc.code, "message": exc.message}}
        if getattr(exc, "details", None):
            body["error"]["details"] = exc.details
        return JSONResponse(body, status_code=exc.status)

    for cls in (AccountError, EducationError, DepositError, SessionError, SignalError):
        app.add_exception_handler(cls, handler)
    app.add_exception_handler(ApiError, api_error_handler)

    from ..brokers.binodex.errors import BinoDexError, BinoDexNotConfigured, BinoDexRelinkRequired, BinoDexUnavailable

    async def binodex(_req: Request, exc: BinoDexError):
        if isinstance(exc, BinoDexRelinkRequired):
            code, status = "bdx_relink", 409
        elif isinstance(exc, BinoDexNotConfigured):
            code, status = "bdx_not_configured", 503
        elif isinstance(exc, BinoDexUnavailable):
            code, status = "bdx_unavailable", 503
        else:
            code, status = "bdx_error", 502
        return JSONResponse({"error": {"code": code, "message": exc.message}}, status_code=status)
    app.add_exception_handler(BinoDexError, binodex)


def container(request: Request):
    return request.app.state.container


@dataclass
class Principal:
    user: User
    role: str


async def current_user(request: Request, authorization: str = Header(default="")) -> Principal:
    c = request.app.state.container
    s = c.settings
    user_id: int | None = None
    if authorization.startswith("Bearer "):
        secret = s.jwt_secret or ("dev-only-secret-" + "x" * 32 if s.debug and not s.bot_token else "")
        try:
            user_id = read_session(authorization[7:], secret)
        except AuthError as exc:
            raise ApiError("session_expired" if "expired" in str(exc) else "unauthorized",
                           "Сессия истекла — открой приложение заново" if "expired" in str(exc)
                           else "Требуется авторизация", 401) from exc
    elif s.debug and s.dev_user_id and not s.bot_token:
        user_id = s.dev_user_id                 # local development only (refused at startup with a bot token)
    if user_id is None:
        raise ApiError("unauthorized", "Требуется авторизация", 401)
    async with session_scope() as db:
        u = await db.get(User, user_id)
    if u is None:
        raise ApiError("unauthorized", "Профиль не найден — открой приложение заново", 401)
    if u.is_blocked:
        raise ApiError("user_blocked", "Аккаунт ограничен администрацией", 403)
    return Principal(u, await role_of(u.id, s.owner_telegram_id))


async def access_of(c, p: Principal):
    """Referral-only access decision for this user (see core/access.py)."""
    from ..core.access import decide
    from ..models import BrokerAccount
    s = c.settings
    async with session_scope() as db:
        acc = await db.get(BrokerAccount, (p.user.id, "binodex"))
    return decide(required=s.access_requires_referral, mock_mode=s.mock_mode, role=p.role, linked=acc is not None,
                  is_partner_client=acc.is_partner_client if acc else None,
                  allowed_user=s.allowed_tg(p.user.id),
                  allowed_account=s.allowed_binodex(acc.external_user_id if acc else None))


async def member(request: Request, p: Principal = Depends(current_user)) -> Principal:
    """current_user + referral-only access. Every product route uses it; only sign-in, profile, broker linking,
    health and the role-checked admin routes do not."""
    a = await access_of(request.app.state.container, p)
    if not a.granted:
        raise ApiError("registration_required", a.message, 403, details=[a.reason])
    return p


def require(permission: str):
    async def dep(p: Principal = Depends(current_user)) -> Principal:
        if not can(p.role, permission):
            raise ApiError("forbidden", "Недостаточно прав", 403)
        return p
    return dep


# ---------------------------------------------------------------------- rate limiting
def parse_rate(spec: str) -> tuple[int, int]:
    try:
        n, per = spec.split("/")
        return int(n), {"second": 1, "minute": 60, "hour": 3600}[per.strip()]
    except (ValueError, KeyError):
        return 60, 60


class RateLimiter:
    """Sliding window per key. In-process; with REDIS_URL the counters are shared between replicas."""

    def __init__(self, redis=None) -> None:
        self.redis = redis
        self._hits: dict[str, deque] = defaultdict(deque)

    async def hit(self, key: str, limit: int, window: int) -> bool:
        if self.redis is not None:
            try:
                bucket = f"rl:{key}:{int(time.time()) // window}"
                n = await self.redis.incr(bucket)
                if n == 1:
                    await self.redis.expire(bucket, window + 1)
                return n <= limit
            except Exception:
                pass
        now = time.monotonic()
        q = self._hits[key]
        while q and now - q[0] > window:
            q.popleft()
        if len(q) >= limit:
            return False
        q.append(now)
        if len(self._hits) > 50_000:
            self._hits.clear()
        return True


def rate_limited(group: str, spec: str | None = None, gated: bool = True):
    async def dep(request: Request, p: Principal = Depends(member if gated else current_user)) -> Principal:
        c = request.app.state.container
        limit, window = parse_rate(spec or c.settings.rate_limit)
        if not await request.app.state.limiter.hit(f"{group}:{p.user.id}", limit, window):
            raise ApiError("rate_limited", "Слишком много запросов, подожди немного", 429)
        return p
    return dep


async def ip_rate_limit(request: Request, group: str, limit: int, window: int) -> None:
    ip = client_ip(request) or "unknown"
    if not await request.app.state.limiter.hit(f"{group}:ip:{ip}", limit, window):
        raise ApiError("rate_limited", "Слишком много запросов", 429)


def client_ip(request: Request) -> str | None:
    """End-user IP behind Railway's proxy: first public address of X-Forwarded-For (Broker API doc: pass the
    user's IP, never the server's)."""
    import ipaddress
    xff = request.headers.get("x-forwarded-for", "")
    for raw in [x.strip() for x in xff.split(",") if x.strip()] + [request.client.host if request.client else ""]:
        try:
            ip = ipaddress.ip_address(raw)
        except ValueError:
            continue
        if ip.is_global:
            return str(ip)
    return None


# ---------------------------------------------------------------------- idempotency
async def idempotent(user_id: int, scope: str, key: str | None, body: dict, run):
    """Replays the stored response for a repeated Idempotency-Key with the same body; 409 for another body."""
    if not key:
        return await run()
    if len(key) > 64:
        raise ApiError("bad_idempotency_key", "Idempotency-Key слишком длинный")
    full = f"{user_id}:{scope}:{key}"
    digest = hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()
    async with session_scope() as s:
        res = await s.execute(pg_insert(IdempotencyRecord).values(key=full, user_id=user_id, scope=scope,
                                                                  request_hash=digest)
                              .on_conflict_do_nothing(index_elements=["key"]))
        inserted = bool(res.rowcount)
        if not inserted:
            rec = await s.get(IdempotencyRecord, full)
    if not inserted:
        if rec.request_hash != digest:
            raise ApiError("idempotency_conflict", "Этот ключ уже использован с другими данными", 409)
        if rec.response is None:
            raise ApiError("idempotency_in_progress", "Запрос уже выполняется", 409)
        if rec.status_code and rec.status_code >= 400:
            raise ApiError(rec.response.get("code", "error"), rec.response.get("message", ""), rec.status_code)
        return rec.response
    try:
        out = await run()
    except Exception as exc:
        code, msg, status = getattr(exc, "code", None), getattr(exc, "message", None), getattr(exc, "status", None)
        async with session_scope() as s:
            rec = await s.get(IdempotencyRecord, full)
            if code and status and 400 <= status < 500:
                rec.response, rec.status_code = {"code": code, "message": msg}, status
            else:
                await s.delete(rec)            # server-side failure: allow a retry with the same key
        raise
    async with session_scope() as s:
        rec = await s.get(IdempotencyRecord, full)
        rec.response, rec.status_code = out, 200
    return out
