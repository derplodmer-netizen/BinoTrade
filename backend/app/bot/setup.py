"""Bot construction, webhook registration and the outgoing notification sender."""
from __future__ import annotations

import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramForbiddenError, TelegramRetryAfter
from aiogram.types import (InlineKeyboardButton, InlineKeyboardMarkup, MenuButtonWebApp,
                           WebAppInfo)
from sqlalchemy import select

from ..core.db import session_scope
from ..models import Notification, User, UserSettings, utcnow
from .admin_bot import build_admin_router
from .user_bot import build_user_router

log = logging.getLogger("bot.setup")

USER_WEBHOOK_PATH = "/telegram/webhook/user"
ADMIN_WEBHOOK_PATH = "/telegram/webhook/admin"


class Bots:
    def __init__(self, c) -> None:
        s = c.settings
        props = DefaultBotProperties(parse_mode=ParseMode.HTML)
        self.user = Bot(s.bot_token, default=props)
        self.user_dp = Dispatcher()
        self.user_dp.include_router(build_user_router(c))
        self.admin = None
        self.admin_dp = None
        same = bool(s.admin_bot_token) and s.admin_bot_token.split(":")[0] == s.bot_token.split(":")[0]
        if same:
            # One bot cannot have two webhooks: the admin one would replace the user one and /start would go silent.
            log.warning("ADMIN_BOT_TOKEN is the same bot as BOT_TOKEN: admin commands run in the main bot")
        if s.admin_bot_token and not same:
            self.admin = Bot(s.admin_bot_token, default=props)
            self.admin_dp = Dispatcher()
            self.admin_dp.include_router(build_admin_router(c))
        else:
            self.user_dp.include_router(build_admin_router(c))   # admin commands in the main bot (role-checked)
        self.username: str | None = None

    async def setup(self, c) -> None:
        """Idempotent and flood-safe: the webhook is (re)set only when Telegram reports a different URL, so
        frequent restarts on Railway do not hit Telegram's rate limit. Each call honours retry_after."""
        s = c.settings
        me = await _tg_call(self.user.get_me)
        self.username = me.username
        if s.webhook_url:
            base = s.webhook_url.rstrip("/")
            await _ensure_webhook(self.user, base + USER_WEBHOOK_PATH, s.webhook_secret,
                                  self.user_dp.resolve_used_update_types())
            if self.admin:
                await _ensure_webhook(self.admin, base + ADMIN_WEBHOOK_PATH, s.webhook_secret,
                                      self.admin_dp.resolve_used_update_types())
        if s.webapp_url:
            try:
                await _tg_call(self.user.set_chat_menu_button, menu_button=MenuButtonWebApp(
                    text=s.app_name, web_app=WebAppInfo(url=s.webapp_url.rstrip("/") + "/")))
            except Exception as exc:
                log.warning("menu button: %s", type(exc).__name__)
        log.info("telegram ready: @%s", self.username)

    async def close(self) -> None:
        for b in (self.user, self.admin):
            if b is not None:
                await b.session.close()


async def _tg_call(fn, *args, attempts: int = 5, **kwargs):
    import asyncio
    for i in range(attempts):
        try:
            return await fn(*args, **kwargs)
        except TelegramRetryAfter as exc:
            if i == attempts - 1:
                raise
            log.info("telegram flood control: waiting %ss", exc.retry_after)
            await asyncio.sleep(min(int(exc.retry_after) + 1, 120))


async def _ensure_webhook(bot: Bot, url: str, secret: str, updates) -> None:
    """Telegram does not report the secret back, so a fingerprint of (bot, url, secret, updates) is stored in the
    database: the webhook is re-registered whenever any of them changed (e.g. a new WEBHOOK_SECRET), and left
    alone on plain restarts (no flood control)."""
    import hashlib

    from ..core.db import session_scope
    from ..models import SystemSetting
    fp = hashlib.sha256(f"{bot.id}|{url}|{secret}|{sorted(updates or [])}".encode()).hexdigest()[:32]
    key = f"_tg_webhook_{bot.id}"
    async with session_scope() as s:
        row = await s.get(SystemSetting, key)
        stored = (row.value or {}).get("v") if row else None
    info = await _tg_call(bot.get_webhook_info)
    if info.last_error_message:
        log.warning("telegram webhook last error: %s (pending updates: %s)", info.last_error_message,
                    info.pending_update_count)
    if info.url == url and stored == fp and not info.last_error_message:
        log.info("telegram webhook already set: %s", url)
        return
    await _tg_call(bot.set_webhook, url, secret_token=secret or None, allowed_updates=updates)
    async with session_scope() as s:
        row = await s.get(SystemSetting, key)
        if row is None:
            s.add(SystemSetting(key=key, value={"v": fp}))
        else:
            row.value = {"v": fp}
    log.info("telegram webhook set: %s", url)


async def setup_in_background(c, bots: "Bots", app_state) -> None:
    """Never blocks API startup; retries until Telegram accepts (up to ~30 min)."""
    import asyncio
    delay = 5
    for _ in range(30):
        try:
            await bots.setup(c)
            app_state.bot_username = bots.username
            return
        except Exception as exc:
            log.error("telegram setup failed (%s), retry in %ss", type(exc).__name__, delay)
            await asyncio.sleep(delay)
            delay = min(delay * 2, 120)


def open_app_keyboard(c, route: str = "", text: str | None = None) -> InlineKeyboardMarkup | None:
    if not c.settings.webapp_url:
        return None
    url = c.settings.webapp_url.rstrip("/") + "/" + (f"#/{route}" if route else "")
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=text or f"Открыть {c.settings.app_name}",
                                                                       web_app=WebAppInfo(url=url))]])


async def send_queued(c, bots: Bots, batch: int = 25) -> int:
    """Deliver queued notifications (one attempt each per round, max 5 attempts)."""
    async with session_scope() as s:
        rows = (await s.execute(select(Notification).where(Notification.status == "queued",
                                                           Notification.attempts < 5)
                                .order_by(Notification.id).limit(batch))).scalars().all()
        items = [(n.id, n.user_id, n.text, dict(n.payload or {})) for n in rows]
    sent = 0
    for nid, uid, text, payload in items:
        async with session_scope() as s:
            st = await s.get(UserSettings, uid)
            u = await s.get(User, uid)
        status, err = "sent", None
        if (st is not None and not st.notifications and payload.get("optional")) or (u is not None and u.bot_blocked):
            status = "failed"
        else:
            try:
                kb = open_app_keyboard(c, payload.get("route", ""), payload.get("button"))
                await bots.user.send_message(uid, text, reply_markup=kb, disable_web_page_preview=True)
                sent += 1
            except TelegramForbiddenError:
                status, err = "failed", "bot blocked"
                async with session_scope() as s:
                    u = await s.get(User, uid)
                    if u:
                        u.bot_blocked = True
            except TelegramRetryAfter as exc:
                log.info("telegram flood control: retry after %s", exc.retry_after)
                status = "queued"
            except Exception as exc:
                status, err = "queued", type(exc).__name__
        async with session_scope() as s:
            n = await s.get(Notification, nid)
            n.attempts += 1
            n.status = status if status != "queued" or n.attempts < 5 else "failed"
            if status == "sent":
                n.sent_at = utcnow()
            if err:
                n.payload = {**(n.payload or {}), "error": err}
        if status == "queued" and err is None:
            break
    return sent
