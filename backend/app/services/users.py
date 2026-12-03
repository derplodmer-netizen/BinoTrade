"""Users: registration from verified Telegram data, roles, referrals, activity events."""
from __future__ import annotations

import logging
import secrets
import string

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from ..admin.permissions import resolve_role
from ..core.db import session_scope
from ..core.masking import mask_name
from ..core.telegram_auth import TgUser
from ..models import ActivityEvent, Referral, User, UserRole, UserSettings, utcnow

log = logging.getLogger("users")
ALPHABET = string.ascii_uppercase + string.digits


def new_ref_code() -> str:
    return "".join(secrets.choice(ALPHABET) for _ in range(8))


def ref_code_from_start(start_param: str | None) -> str | None:
    if start_param and start_param.startswith("ref_"):
        code = start_param[4:].upper()
        if 6 <= len(code) <= 16 and all(ch in ALPHABET for ch in code):
            return code
    return None


async def add_activity(kind: str, text: str, *, user_id: int | None = None, is_demo: bool = False) -> None:
    """`{who}` in the text becomes the masked name of user_id (Telegram first name, else username)."""
    async with session_scope() as s:
        if "{who}" in text:
            u = await s.get(User, user_id) if user_id is not None else None
            text = text.replace("{who}", mask_name((u.first_name or u.username) if u else None))
        s.add(ActivityEvent(kind=kind, text=text[:200], user_id=user_id, is_demo=is_demo))


async def get_or_create(tg: TgUser, tokens, welcome_tokens: int) -> tuple[User, bool]:
    """Returns (user, created). Repeated logins update the profile and never repeat bonuses."""
    created = False
    async with session_scope() as s:
        u = await s.get(User, tg.id)
        if u is None:
            ref = ref_code_from_start(tg.start_param)
            referrer = None
            if ref:
                referrer = (await s.execute(select(User).where(User.ref_code == ref))).scalar()
            u = User(id=tg.id, username=tg.username, first_name=tg.first_name, last_name=tg.last_name,
                     language=tg.language, photo_url=tg.photo_url, ref_code=new_ref_code(),
                     referrer_id=referrer.id if referrer and referrer.id != tg.id else None, last_seen_at=utcnow())
            s.add(u)
            s.add(UserSettings(user_id=tg.id, language=(tg.language or "ru")[:2]))
            try:
                await s.flush()
            except IntegrityError:          # concurrent first login: the other request created the user
                await s.rollback()
                async with session_scope() as s2:
                    return await s2.get(User, tg.id), False
            if u.referrer_id:
                s.add(Referral(referrer_id=u.referrer_id, referred_id=u.id))
            created = True
        else:
            u.username, u.first_name, u.last_name = tg.username, tg.first_name, tg.last_name
            u.photo_url, u.last_seen_at = tg.photo_url, utcnow()
            if tg.language:
                u.language = tg.language
    if created:
        await tokens.welcome(tg.id, welcome_tokens)
        await add_activity("signup", "{who} присоединился к BinoTrade", user_id=tg.id)
        log.info("user %s registered (referrer=%s)", tg.id, u.referrer_id)
    return u, created


async def role_of(user_id: int, owner_id: int) -> str:
    async with session_scope() as s:
        r = await s.get(UserRole, user_id)
    return resolve_role(user_id, owner_id, r.role if r else None)
