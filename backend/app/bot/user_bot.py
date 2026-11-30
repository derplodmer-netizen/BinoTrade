"""Telegram bot: entry point, notifications and support. The Mini App is the product; the bot does not
duplicate it. Updates arrive by webhook verified with WEBHOOK_SECRET (X-Telegram-Bot-Api-Secret-Token), so
`message.from_user` is Telegram's own data."""
from __future__ import annotations

import logging

from aiogram import F, Router
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message, WebAppInfo

from ..core.telegram_auth import TgUser
from ..services.users import get_or_create

log = logging.getLogger("bot")


def webapp(url: str, route: str = "") -> WebAppInfo:
    base = url.rstrip("/") + "/"
    return WebAppInfo(url=f"{base}#/{route}" if route else base)


def main_keyboard(c) -> InlineKeyboardMarkup:
    s = c.settings
    rows = []
    if s.webapp_url:
        rows.append([InlineKeyboardButton(text=f"Открыть {s.app_name}", web_app=webapp(s.webapp_url))])
        rows.append([InlineKeyboardButton(text="Обучение", web_app=webapp(s.webapp_url, "education")),
                     InlineKeyboardButton(text="Мой аккаунт", web_app=webapp(s.webapp_url, "profile"))])
    rows.append([InlineKeyboardButton(text="Поддержка", url=f"https://t.me/{s.support_username.lstrip('@')}")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def welcome_text(app_name: str) -> str:
    return (f"<b>Добро пожаловать в {app_name}.</b>\n\n"
            "Торговые сигналы, аналитика, автоматизация и обучение — в одном приложении.\n\n"
            "Открой приложение, чтобы подключить аккаунт, изучить доступные инструменты и настроить торговый режим.\n\n"
            "<i>Торговля связана с риском потери средств. Сигналы и автоматизация не гарантируют прибыль.</i>")


def build_user_router(c) -> Router:
    r = Router(name="user")

    @r.message(CommandStart())
    async def start(message: Message, command: CommandObject):
        u = message.from_user
        if u is None or u.is_bot:
            return
        eff = await c.runtime.effective()
        tg = TgUser(id=u.id, first_name=u.first_name, last_name=u.last_name, username=u.username,
                    language=u.language_code, photo_url=None, start_param=(command.args or None), auth_date=0)
        try:
            await get_or_create(tg, c.tokens, eff.welcome_tokens)
        except Exception:
            log.exception("registration from /start failed for %s", u.id)
        await message.answer(welcome_text(c.settings.app_name), reply_markup=main_keyboard(c))

    @r.message(Command("help"))
    async def help_(message: Message):
        await message.answer("Команды:\n/start — главное меню\n/support — связаться с поддержкой\n"
                             "/stop — остановить все мои автоматические сессии", reply_markup=main_keyboard(c))

    @r.message(Command("support"))
    async def support(message: Message):
        await message.answer(f"Поддержка {c.settings.app_name}: @{c.settings.support_username.lstrip('@')}")

    @r.message(Command("stop"))
    async def stop_all(message: Message):
        """Personal kill switch from the chat: stops every running auto-trade session of the user."""
        from ..services.sessions import kill_user
        if message.from_user is None:
            return
        try:
            n = await kill_user(message.from_user.id, True)
        except Exception:
            await message.answer("Открой приложение один раз, чтобы создать профиль.")
            return
        await message.answer(f"Личный стоп включён. Остановка сессий: {n}. Выключить его можно в профиле приложения.")

    @r.callback_query(F.data == "noop")
    async def noop(cb: CallbackQuery):
        await cb.answer()

    return r
