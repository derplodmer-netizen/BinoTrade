"""Telegram Mini App initData validation and short-lived API sessions.

initData check follows https://core.telegram.org/bots/webapps#validating-data-received-via-the-mini-app
(ported from KAIRO VISION PRODUCTION app/api/auth.py, with two additions: auth_date in the future is
refused, and the user object must carry an integer id).

Flow: the Mini App sends initData once to POST /api/v1/auth/telegram; the server validates it and returns
a JWT (HS256, JWT_SECRET, default 1 hour). Every later request carries `Authorization: Bearer <jwt>`.
The Telegram id is never taken from the client without this validation.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import time
import uuid
from dataclasses import dataclass
from urllib.parse import parse_qsl

import jwt

CLOCK_SKEW_SEC = 60


class AuthError(ValueError):
    pass


@dataclass(frozen=True)
class TgUser:
    id: int
    first_name: str | None
    last_name: str | None
    username: str | None
    language: str | None
    photo_url: str | None
    start_param: str | None
    auth_date: int


def validate_init_data(init_data: str, bot_token: str, ttl_sec: int, now: float | None = None) -> TgUser:
    if not bot_token:
        raise AuthError("bot token is not configured")
    if not init_data or len(init_data) > 8192:
        raise AuthError("initData missing")
    pairs = dict(parse_qsl(init_data, keep_blank_values=True, strict_parsing=False))
    received = pairs.pop("hash", None)      # every other field, 'signature' included, is in the check string
    if not received:
        raise AuthError("hash missing")
    check_string = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
    secret = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    calc = hmac.new(secret, check_string.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(calc, received):
        raise AuthError("bad signature")
    now = time.time() if now is None else now
    try:
        auth_date = int(pairs.get("auth_date", "0"))
    except ValueError as exc:
        raise AuthError("bad auth_date") from exc
    if auth_date <= 0 or auth_date > now + CLOCK_SKEW_SEC:
        raise AuthError("bad auth_date")
    if ttl_sec and now - auth_date > ttl_sec:
        raise AuthError("initData expired")
    try:
        user = json.loads(pairs.get("user", "{}"))
    except json.JSONDecodeError as exc:
        raise AuthError("bad user") from exc
    uid = user.get("id") if isinstance(user, dict) else None
    if not isinstance(uid, int) or isinstance(uid, bool) or uid <= 0:
        raise AuthError("user missing")
    return TgUser(id=uid, first_name=user.get("first_name"), last_name=user.get("last_name"),
                  username=user.get("username"), language=user.get("language_code"),
                  photo_url=user.get("photo_url"), start_param=pairs.get("start_param"), auth_date=auth_date)


def sign_init_data(fields: dict, bot_token: str) -> str:
    """Build a correctly signed initData string (tests and local tools only)."""
    from urllib.parse import urlencode
    data = {k: (json.dumps(v, separators=(",", ":")) if isinstance(v, dict) else str(v)) for k, v in fields.items()}
    check_string = "\n".join(f"{k}={v}" for k, v in sorted(data.items()))
    secret = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    data["hash"] = hmac.new(secret, check_string.encode(), hashlib.sha256).hexdigest()
    return urlencode(data)


# ---------------------------------------------------------------------- API session tokens
def issue_session(user_id: int, secret: str, ttl_sec: int, now: float | None = None) -> tuple[str, int]:
    if not secret:
        raise AuthError("JWT_SECRET is not configured")
    now = int(time.time() if now is None else now)
    exp = now + ttl_sec
    token = jwt.encode({"sub": str(user_id), "iat": now, "exp": exp, "jti": uuid.uuid4().hex, "typ": "bt"},
                       secret, algorithm="HS256")
    return token, exp


def read_session(token: str, secret: str) -> int:
    if not secret:
        raise AuthError("JWT_SECRET is not configured")
    try:
        claims = jwt.decode(token, secret, algorithms=["HS256"], options={"require": ["exp", "sub", "iat"]})
    except jwt.ExpiredSignatureError as exc:
        raise AuthError("session expired") from exc
    except jwt.PyJWTError as exc:
        raise AuthError("bad session") from exc
    if claims.get("typ") != "bt":
        raise AuthError("bad session")
    try:
        return int(claims["sub"])
    except (TypeError, ValueError) as exc:
        raise AuthError("bad session") from exc
