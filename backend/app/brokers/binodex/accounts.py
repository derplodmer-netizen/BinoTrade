"""Linking Telegram users to BinoDex accounts and keeping their tokens valid.
(Ported from KAIRO VISION PRODUCTION services/broker_accounts.py.)

BinoTrade changes, all required by the official Broker API documentation:
  * the refresh token is single-use and re-using an old one revokes the whole session chain. The API and the
    worker are separate processes, so the per-process asyncio.Lock of Kairo is not enough: access_token() now
    holds a row lock (SELECT ... FOR UPDATE) on broker_accounts across the refresh call. A second process waits,
    then sees the new token and does not refresh again;
  * second linking method: OAuth 2.0 authorization code (link_oauth);
  * optional requirement that the account is attributed to the partner (BINODEX_REQUIRE_PARTNER_CLIENT).

Flow (same calls as the official broker-web email login):
    send_code(email)  -> POST /broker/user-auth/email/send-code
    link(email, code) -> POST /broker/user-auth/email/login, then GET /broker/user to check the token
    access_token()    -> decrypts, refreshes through POST /broker/user-auth/refresh when close to expiry

Tokens live only in broker_accounts, encrypted with TokenCipher. Nothing here returns a token
to the API layer except access_token(), which is meant for server-side broker calls.
"""
from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from ...core.db import session_scope
from ...models import BrokerAccount, utcnow
from ...tokens.service import split_new_deposits
from .client import BinoDexClient
from .crypto import TokenCipher
from .errors import (
    BinoDexApiError,
    BinoDexBadResponse,
    BinoDexError,
    BinoDexRelinkRequired,
)
from .types import LoginResult, Restrictions, TokenPair

log = logging.getLogger("binodex.accounts")

BROKER = "binodex"
REFRESH_MARGIN = timedelta(seconds=120)
EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,190}\.[^@\s]{2,}$")
CODE_RE = re.compile(r"^[A-Za-z0-9]{3,12}$")


_EXPIRED_RE = re.compile(r"expir|истек|истёк|просроч", re.I)
_CODE_RE = re.compile(r"\bcode\b|\bкод", re.I)


def classify_login_error(exc: BinoDexApiError) -> "AccountError":
    """Map a BinoDex login/send-code rejection to a stable code for the mini app.

    BinoDex wording is not documented; broker-web only shows error.message. Classification
    uses details.field == "code" (the format broker-web forwards) and the message text, and
    falls back to the original BinoDex message.
    """
    details = exc.details if isinstance(exc.details, dict) else {}
    if exc.status == 401 or "client credentials" in (exc.message or "").lower():
        # Our BINODEX_CLIENT_ID / BINODEX_CLIENT_SECRET were rejected: a server problem, not the user's.
        log.error("binodex rejected the Broker API client credentials (check BINODEX_CLIENT_ID / "
                  "BINODEX_CLIENT_SECRET in the cabinet; the secret is shown once and may have been reissued)")
        return AccountError("server_misconfigured", "Подключение Binodex временно недоступно: сервер не прошёл "
                                                    "проверку у Binodex. Мы уже разбираемся, попробуй позже.", 503)
    if exc.status == 403:
        return AccountError("account_blocked", "Аккаунт BinoDex заблокирован. Обратись в поддержку BinoDex.", 403)
    if exc.is_rate_limited:
        return AccountError("rate_limited", "Слишком много попыток. Подожди несколько минут и попробуй снова.", 429)
    if _EXPIRED_RE.search(exc.message or ""):
        return AccountError("code_expired", "Срок действия кода истёк. Запроси новый код.", 400)
    if details.get("field") == "code" or _CODE_RE.search(exc.message or ""):
        return AccountError("code_invalid", "Неверный код. Проверь письмо и попробуй ещё раз.", 400)
    if details.get("field") == "email":
        return AccountError("bad_email", exc.message or "Проверь адрес электронной почты", 400)
    return AccountError("binodex_rejected", exc.message or "BinoDex отклонил запрос", 400)


class AccountError(Exception):
    """User-facing error of the linking flow (code + Russian message)."""

    def __init__(self, code: str, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


@dataclass(frozen=True)
class LinkedAccount:
    """What the mini app is allowed to see. No tokens."""
    linked: bool
    status: str | None = None
    external_user_id: int | None = None
    email_masked: str | None = None
    nickname: str | None = None
    is_verified: bool | None = None
    restrictions: dict | None = None
    linked_at: str | None = None

    def to_dict(self) -> dict:
        if not self.linked:
            return {"linked": False}
        return dict(self.__dict__)


def _cents(v) -> int | None:
    return int(round(float(v) * 100)) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def mask_email(email: str) -> str:
    name, _, domain = email.partition("@")
    if not domain:
        return "***"
    head = name[:2] if len(name) > 2 else name[:1]
    return f"{head}***@{domain}"


def normalize_email(email: str) -> str:
    value = (email or "").strip().lower()
    if not EMAIL_RE.match(value):
        raise AccountError("bad_email", "Проверь адрес электронной почты")
    return value


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _public(acc: BrokerAccount | None) -> LinkedAccount:
    if acc is None:
        return LinkedAccount(linked=False)
    profile = acc.profile or {}
    return LinkedAccount(linked=True, status=acc.status, external_user_id=acc.external_user_id,
                         email_masked=mask_email(acc.email), nickname=profile.get("nickname") or None,
                         is_verified=profile.get("is_verified") is True,
                         restrictions=Restrictions.parse(profile.get("restrictions")).to_dict(),
                         linked_at=_aware(acc.linked_at).isoformat() if acc.linked_at else None)


class BrokerAccountService:
    def __init__(self, client: BinoDexClient, cipher: TokenCipher, partner_code: str = "",
                 require_partner_client: bool = False, partner_api=None) -> None:
        self.client = client
        self.cipher = cipher
        self.partner_code = partner_code or None
        self.require_partner_client = require_partner_client
        self.partner_api = partner_api        # PartnerApiClient | None: second attribution check
        # async (user_id, external_user_id, [(deposit number, amount usd | None)]) -> None; set by the container
        self.on_new_deposits = None
        self._locks: dict[int, asyncio.Lock] = {}

    def _lock(self, user_id: int) -> asyncio.Lock:
        return self._locks.setdefault(user_id, asyncio.Lock())

    # ------------------------------------------------------------------ linking
    async def send_code(self, email: str, ip: str | None = None) -> None:
        email = normalize_email(email)
        try:
            ok = await self.client.send_code(email, ip)
        except BinoDexApiError as exc:
            raise classify_login_error(exc) from exc
        if not ok:
            raise AccountError("code_not_sent", "BinoDex не отправил код, попробуй позже")

    async def link(self, user_id: int, email: str, code: str, ip: str | None = None) -> LinkedAccount:
        email = normalize_email(email)
        code = (code or "").strip()
        if not CODE_RE.match(code):
            raise AccountError("bad_code", "Введи код из письма")
        try:
            result = await self.client.login(email, code, self.partner_code, ip)
        except BinoDexApiError as exc:
            raise classify_login_error(exc) from exc
        return await self._store_link(user_id, email, result, "otp")

    async def link_oauth(self, user_id: int, code: str, redirect_uri: str) -> LinkedAccount:
        """OAuth 2.0 authorization code -> tokens (POST /broker/oauth/token). The code lives 120 s and is
        single-use; the caller has already checked the signed `state` that binds it to this user."""
        if not code or len(code) > 512:
            raise AccountError("bad_code", "Код авторизации отсутствует")
        try:
            result = await self.client.oauth_token(code, redirect_uri)
        except BinoDexApiError as exc:
            if exc.status == 401:
                raise AccountError("server_misconfigured", "Ключи Binodex на сервере неверны", 502) from exc
            raise AccountError("code_invalid", "Код входа Binodex недействителен или истёк, попробуй снова") from exc
        email = (result.user.email or "").strip().lower() or f"id{result.user.id}@oauth.binodex"
        return await self._store_link(user_id, email, result, "oauth")

    async def _store_link(self, user_id: int, email: str, result: LoginResult, method: str) -> LinkedAccount:
        try:
            # Make sure the token really works before storing it.
            broker_user = await self.client.get_user(result.tokens.access_token)
        except BinoDexApiError as exc:
            raise classify_login_error(exc) from exc
        if broker_user.id != result.user.id:
            raise BinoDexBadResponse("login user id does not match /broker/user id")
        login_flag = result.user.is_partner_client
        partner = login_flag
        api_result = "not_configured"
        if not partner and self.partner_api is not None and getattr(self.partner_api, "configured", False):
            try:
                partner = (await self.partner_api.trader(result.user.id)) is not None
                api_result = "ours" if partner else "not_ours"
            except Exception as exc:      # Partner API is optional; never block linking on its outage
                api_result = f"error:{type(exc).__name__}:{getattr(exc, 'status', '')}"
        elif partner:
            api_result = "skipped"
        # One line per link attempt, so "nobody gets in" can be diagnosed from the logs.
        log.info("binodex link: trader_id=%s method=%s is_partner_client(login)=%s partner_api=%s -> partner=%s",
                 result.user.id, method, login_flag, api_result, bool(partner))
        # The account is stored either way; access to the app is decided by core.access (role exemptions apply,
        # the onboarding screen explains "not_partner"). Re-linking re-runs this check.

        async with self._lock(user_id):
            async with session_scope() as s:
                other = (await s.execute(select(BrokerAccount).where(
                    BrokerAccount.broker == BROKER, BrokerAccount.external_user_id == result.user.id,
                    BrokerAccount.user_id != user_id))).scalar()
                if other is not None:
                    raise AccountError("already_linked", "Этот аккаунт BinoDex уже подключён к другому профилю", 409)
                acc = await s.get(BrokerAccount, (user_id, BROKER))
                if acc is None:
                    acc = BrokerAccount(user_id=user_id, broker=BROKER, linked_at=utcnow())
                    s.add(acc)
                if acc.external_user_id != result.user.id:
                    acc.deposits_count = None        # another Binodex account: new deposit baseline
                    acc.deposits_total_cents = None
                acc.external_user_id = result.user.id
                acc.email = email
                profile = dict(result.user.raw)
                if method == "oauth" and not isinstance(profile.get("restrictions"), dict):
                    # The OAuth token response carries only id/email/is_partner_client (Broker API doc). Restrictions
                    # are unknown, not "forbidden": Binodex still enforces them on every trade and its refusal stops
                    # the session. The profile shows them as unknown; an e-mail code login refreshes them.
                    profile["restrictions"] = {"can_trade": True, "is_islamic_account": False,
                                               "assets_disabled": {"otc": False, "market": False, "list": []}}
                    profile["restrictions_unknown"] = True
                acc.profile = profile
                acc.status = "active"
                acc.link_method = method
                acc.is_partner_client = bool(partner)
                self._store_tokens(acc, result.tokens)
                need_baseline = acc.deposits_count is None
                await s.flush()
                log.info("user %s linked binodex account %s", user_id, result.user.id)
                linked = _public(acc)
        if need_baseline:
            # deposit baseline at link time: only deposits made after linking earn the token bonus
            try:
                summary = await self.client.payments_summary(result.tokens.access_token)
                async with session_scope() as s:
                    acc = await s.get(BrokerAccount, (user_id, BROKER))
                    if acc is not None and acc.deposits_count is None:
                        acc.deposits_count = int(summary["deposits"]["count"])
                        acc.deposits_total_cents = _cents(summary["deposits"].get("total"))
            except BinoDexError as exc:
                log.info("deposit baseline for %s unavailable: %s", user_id, exc.message)
        return linked

    async def unlink(self, user_id: int) -> None:
        # broker-web logout only drops cookies: BinoDex has no revoke endpoint in the official code.
        async with self._lock(user_id):
            async with session_scope() as s:
                acc = await s.get(BrokerAccount, (user_id, BROKER))
                if acc is not None:
                    await s.delete(acc)
                    log.info("user %s unlinked binodex", user_id)

    async def status(self, user_id: int) -> LinkedAccount:
        async with session_scope() as s:
            return _public(await s.get(BrokerAccount, (user_id, BROKER)))

    async def restrictions(self, user_id: int) -> Restrictions | None:
        async with session_scope() as s:
            acc = await s.get(BrokerAccount, (user_id, BROKER))
            return None if acc is None else Restrictions.parse((acc.profile or {}).get("restrictions"))

    # ------------------------------------------------------------------ balances
    async def balances(self, user_id: int) -> dict:
        """Demo and real balances of the linked account, kept apart. Retries once with a refreshed
        token when BinoDex rejects a token that looked valid (revoked or clock skew)."""
        token = await self.access_token(user_id)
        try:
            user = await self.client.get_user(token)
        except BinoDexApiError as exc:
            if not exc.is_auth:
                raise
            user = await self.client.get_user(await self.access_token(user_id, force_refresh=True))
        async with session_scope() as s:
            acc = await s.get(BrokerAccount, (user_id, BROKER))
            if acc is not None:
                acc.real_total_cents = int(round(user.real.total * 100))
                acc.demo_total_cents = int(round(user.demo.total * 100))
                acc.balance_checked_at = utcnow()
        # Deposits: lifetime count from the payments summary (a user who deposited and lost it still counts).
        new_deposits: list[tuple[int, float | None]] = []
        ext_id = None
        try:
            summary = await self.client.payments_summary(await self.access_token(user_id))
            count = int(summary["deposits"]["count"])
            total_cents = _cents(summary["deposits"].get("total"))
            last = summary.get("last_deposit") if isinstance(summary.get("last_deposit"), dict) else {}
            last_sum = last.get("sum") if isinstance(last.get("sum"), (int, float)) else None
            async with session_scope() as s:
                acc = await s.get(BrokerAccount, (user_id, BROKER), with_for_update=True)
                if acc is not None:
                    # Deposits made after linking (on the Binodex site) earn the bonus; the first reading is the
                    # baseline, so deposits made before linking do not.
                    if acc.deposits_count is not None and count > acc.deposits_count:
                        delta = ((total_cents - acc.deposits_total_cents) / 100
                                 if total_cents is not None and acc.deposits_total_cents is not None else None)
                        amounts = split_new_deposits(count - acc.deposits_count, delta, last_sum)
                        new_deposits = list(zip(range(acc.deposits_count + 1, count + 1), amounts))
                    acc.deposits_count = count
                    acc.deposits_total_cents = total_cents
                    ext_id = acc.external_user_id
        except BinoDexError as exc:   # older API hosts may lack the route: keep the previous value
            log.info("payments summary for %s unavailable: %s", user_id, exc.message)
        if new_deposits and self.on_new_deposits is not None:
            try:
                await self.on_new_deposits(user_id, ext_id, new_deposits)
            except Exception:
                log.exception("deposit bonus for %s failed", user_id)

        def side(b):
            return {"available": b.available, "held": b.held, "total": b.total}
        return {"demo": side(user.demo), "real": side(user.real), "min_trade_amount": user.min_trade_amount,
                "level": user.level.code}

    async def refresh_all_balances(self, pause: float = 0.3) -> dict:
        """Refresh the stored balances of every active linked account (broadcast audiences)."""
        async with session_scope() as s:
            ids = list((await s.execute(select(BrokerAccount.user_id).where(
                BrokerAccount.broker == BROKER, BrokerAccount.status == "active"))).scalars())
        ok = failed = 0
        for uid in ids:
            try:
                await self.balances(uid)
                ok += 1
            except BinoDexError as exc:
                failed += 1
                log.info("balance refresh for %s failed: %s", uid, exc.message)
            await asyncio.sleep(pause)
        log.info("binodex balances refreshed: ok=%s failed=%s", ok, failed)
        return {"ok": ok, "failed": failed}

    async def refresh_forever(self, interval: float = 6 * 3600) -> None:
        while True:
            await asyncio.sleep(interval)
            try:
                await self.refresh_all_balances()
            except Exception:
                log.exception("balance refresh round failed")

    # ------------------------------------------------------------------ tokens
    def _store_tokens(self, acc: BrokerAccount, tokens: TokenPair) -> None:
        acc.access_token_enc = self.cipher.encrypt(tokens.access_token)
        acc.refresh_token_enc = self.cipher.encrypt(tokens.refresh_token)
        acc.access_expires_at = utcnow() + timedelta(seconds=tokens.expires_in)

    async def _mark_relink(self, user_id: int, why: str) -> None:
        async with session_scope() as s:
            acc = await s.get(BrokerAccount, (user_id, BROKER))
            if acc is not None and acc.status != "relink_required":
                acc.status = "relink_required"
                log.warning("user %s binodex account needs relink: %s", user_id, why)

    async def access_token(self, user_id: int, force_refresh: bool = False) -> str:
        """Valid access token for server-side calls. Raises BinoDexRelinkRequired when the user
        has to log in again, BinoDexUnavailable when BinoDex cannot be reached (tokens are kept).

        Cross-process safety: the refresh happens while this transaction holds FOR UPDATE on the account row.
        A concurrent caller in another process blocks on the row, then reads the already-rotated token.
        `force_refresh` is honoured only if nobody refreshed in the meantime (the token we were given is
        still the stored one), so a burst of 401s never rotates the token twice."""
        async with self._lock(user_id):
            seen_enc = None
            async with session_scope() as s:
                acc = await s.get(BrokerAccount, (user_id, BROKER))
                if acc is None:
                    raise BinoDexRelinkRequired("Аккаунт BinoDex не подключён")
                if acc.status != "active":
                    raise BinoDexRelinkRequired("Нужно заново подключить BinoDex")
                fresh = _aware(acc.access_expires_at) - utcnow() > REFRESH_MARGIN
                if fresh and not force_refresh:
                    access_enc = acc.access_token_enc
                else:
                    access_enc, seen_enc = None, acc.access_token_enc
            if access_enc is not None:
                try:
                    return self.cipher.decrypt(access_enc)
                except BinoDexRelinkRequired:
                    await self._mark_relink(user_id, "token decryption failed")
                    raise

            relink_reason: str | None = None
            async with session_scope() as s:
                acc = (await s.execute(select(BrokerAccount).where(
                    BrokerAccount.user_id == user_id, BrokerAccount.broker == BROKER)
                    .with_for_update())).scalar()
                if acc is None:
                    raise BinoDexRelinkRequired("Аккаунт BinoDex не подключён")
                if acc.status != "active":
                    raise BinoDexRelinkRequired("Нужно заново подключить BinoDex")
                still_fresh = _aware(acc.access_expires_at) - utcnow() > REFRESH_MARGIN
                if acc.access_token_enc != seen_enc and still_fresh:
                    # Another process refreshed while we waited for the row: use its token.
                    try:
                        return self.cipher.decrypt(acc.access_token_enc)
                    except BinoDexRelinkRequired:
                        relink_reason = "token decryption failed"
                if relink_reason is None:
                    try:
                        refresh_token = self.cipher.decrypt(acc.refresh_token_enc)
                    except BinoDexRelinkRequired:
                        relink_reason = "token decryption failed"
                if relink_reason is None:
                    try:
                        tokens = await self.client.refresh(refresh_token)
                    except BinoDexApiError as exc:
                        # 4xx on refresh: the refresh token is dead (expired, revoked or already rotated).
                        relink_reason = f"refresh {exc.status}"
                    else:
                        self._store_tokens(acc, tokens)
                        log.info("user %s binodex token refreshed", user_id)
                        return tokens.access_token
            # Persist the relink mark in its own transaction (the one above is closed now).
            await self._mark_relink(user_id, relink_reason)
            if relink_reason.startswith("refresh"):
                raise BinoDexRelinkRequired("Сессия BinoDex истекла, подключи аккаунт заново")
            raise BinoDexRelinkRequired("Не удалось расшифровать токены BinoDex")


__all__ = ["AccountError", "BrokerAccountService", "LinkedAccount", "BinoDexError", "mask_email"]
