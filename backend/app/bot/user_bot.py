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


def main_keyboard(c, need_registration: bool = False) -> InlineKeyboardMarkup:
    s = c.settings
    rows = []
    if need_registration and s.binodex_ref_link:
        rows.append([InlineKeyboardButton(text="1. Регистрация в Binodex", url=s.binodex_ref_link)])
        if s.webapp_url:
            rows.append([InlineKeyboardButton(text="2. Подключить аккаунт", web_app=webapp(s.webapp_url))])
        rows.append([InlineKeyboardButton(text="Поддержка", url=f"https://t.me/{s.support_username.lstrip('@')}")])
        return InlineKeyboardMarkup(inline_keyboard=rows)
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


def registration_text(app_name: str) -> str:
    return (f"\n\n<b>Доступ к {app_name} открывается после регистрации в Binodex по нашей ссылке.</b>\n"
            "1. Зарегистрируйся по кнопке ниже.\n2. Открой приложение и подключи этот аккаунт по коду из письма.")


async def needs_registration(c, user_id: int) -> bool:
    from ..core.access import decide
    from ..core.db import session_scope
    from ..models import BrokerAccount
    from ..services.users import role_of
    async with session_scope() as s:
        acc = await s.get(BrokerAccount, (user_id, "binodex"))
    role = await role_of(user_id, c.settings.owner_telegram_id)
    a = decide(required=c.settings.access_requires_referral, mock_mode=c.settings.mock_mode, role=role,
               linked=acc is not None, is_partner_client=acc.is_partner_client if acc else None)
    return not a.granted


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
        try:
            need = await needs_registration(c, u.id)
        except Exception:
            need = c.settings.access_requires_referral and not c.settings.mock_mode
        text = welcome_text(c.settings.app_name) + (registration_text(c.settings.app_name) if need else "")
        await message.answer(text, reply_markup=main_keyboard(c, need))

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
