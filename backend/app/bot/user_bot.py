"""Telegram bot: entry point, notifications and support. The Mini App is the product; the bot does not
duplicate it. Updates arrive by webhook verified with WEBHOOK_SECRET (X-Telegram-Bot-Api-Secret-Token), so
`message.from_user` is Telegram's own data."""
from __future__ import annotations

import asyncio
import logging
from pathlib import Path

from aiogram import F, Router
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import CallbackQuery, FSInputFile, InlineKeyboardButton, InlineKeyboardMarkup, Message, WebAppInfo

from ..core.telegram_auth import TgUser
from ..services.users import get_or_create

log = logging.getLogger("bot")

# Banners in the Mini App style (rendered by tools/make_bot_banners.py). Uploaded once, then sent by file_id.
ASSETS = Path(__file__).with_name("assets")
_file_ids: dict[str, str] = {}


async def answer_banner(message: Message, name: str, text: str, reply_markup=None) -> None:
    """Photo with the text as caption; plain text if the picture cannot be sent (missing file, Telegram error)."""
    path = ASSETS / f"{name}.png"
    if len(text) <= 1024 and (name in _file_ids or path.exists()):
        try:
            sent = await asyncio.wait_for(message.answer_photo(_file_ids.get(name) or FSInputFile(path), caption=text,
                                                               reply_markup=reply_markup), timeout=10)
            if sent.photo:
                _file_ids[name] = sent.photo[-1].file_id
            return
        except Exception as exc:
            _file_ids.pop(name, None)
            log.warning("banner %s not sent (%s: %s), answering with text", name, type(exc).__name__, exc)
    await message.answer(text, reply_markup=reply_markup)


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
        rows.append([InlineKeyboardButton(text="Токены", web_app=webapp(s.webapp_url, "tokens")),
                     InlineKeyboardButton(text="Мой аккаунт", web_app=webapp(s.webapp_url, "profile"))])
    rows.append([InlineKeyboardButton(text="Поддержка", url=f"https://t.me/{s.support_username.lstrip('@')}")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def welcome_text(app_name: str) -> str:
    return (f"<b>Добро пожаловать в {app_name}.</b>\n\n"
            "Сигналы на опционы Binodex: направление, время входа и закрытия.\n\n"
            "Открой приложение, чтобы подключить аккаунт и выбрать рынок.\n\n"
            "<i>Торговля связана с риском потери средств. Сигналы не гарантируют прибыль.</i>")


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
               linked=acc is not None, is_partner_client=acc.is_partner_client if acc else None,
               allowed_user=c.settings.allowed_tg(user_id),
               allowed_account=c.settings.allowed_binodex(acc.external_user_id if acc else None))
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
        await answer_banner(message, "register" if need else "welcome", text, main_keyboard(c, need))

    @r.message(Command("help"))
    async def help_(message: Message):
        await answer_banner(message, "help", "Команды:\n/start — главное меню\n/support — связаться с поддержкой\n"
                            "/stop — личный стоп: запретить любые сделки на моём счёте", main_keyboard(c))

    @r.message(Command("support"))
    async def support(message: Message):
        await answer_banner(message, "support", f"Поддержка {c.settings.app_name}: @{c.settings.support_username.lstrip('@')}")

    @r.message(Command("stop"))
    async def stop_all(message: Message):
        """Personal stop from the chat: no trades on the user's account (including managed ones) until switched off."""
        from ..services.sessions import kill_user
        if message.from_user is None:
            return
        try:
            await kill_user(message.from_user.id, True)
        except Exception:
            await message.answer("Открой приложение один раз, чтобы создать профиль.")
            return
        await answer_banner(message, "stop", "Личный стоп включён: сделки на твоём счёте запрещены, в том числе от трейдера. Выключить можно в профиле приложения.")

    @r.callback_query(F.data == "noop")
    async def noop(cb: CallbackQuery):
        await cb.answer()

    return r
