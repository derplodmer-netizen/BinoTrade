"""Telegram admin interface. Roles are checked on the server for every command (OWNER_TELEGRAM_ID + roles in
the database). Commands use the same services and permission table as the web dashboard, every change is
written to the audit log with via='bot', and nothing here can loosen environment limits or trade for a user."""
from __future__ import annotations

import logging
import secrets

from aiogram import Router
from aiogram.filters import Command, CommandObject
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message, WebAppInfo
from sqlalchemy import func, or_, select

from ..admin.permissions import can
from ..core.db import ping, session_scope
from ..models import BrokerAccount, TradeSession, User, utcnow
from ..services.runtime import write_audit
from ..services.sessions import kill_user
from ..services.users import role_of
from ..tokens.service import InsufficientTokens
from ..trading.ports import ACTIVE

log = logging.getLogger("bot.admin")

HELP = """<b>Админ-команды</b>
/stats — сводка
/users — все пользователи бота файлом (CSV)
/user &lt;id|@username&gt; — карточка пользователя
/tokens &lt;id&gt; &lt;+N|-N&gt; &lt;причина&gt; — начислить или списать токены
/block &lt;id&gt; &lt;причина&gt; · /unblock &lt;id&gt; &lt;причина&gt;
/kill on|off &lt;причина&gt; — глобальный стоп торговли
/userkill &lt;id&gt; on|off &lt;причина&gt; — личный стоп пользователя
/trading — статус REAL и сигналов
/health — состояние API, БД, брокера, worker
/errors — последние сессии, остановленные из-за ошибок
/panel — открыть админ-панель"""


async def _guard(c, message: Message, permission: str) -> str | None:
    if message.from_user is None:
        return None
    role = await role_of(message.from_user.id, c.settings.owner_telegram_id)
    if not can(role, permission):
        if role != "USER":
            await message.answer("Недостаточно прав для этой команды.")
        return None                     # regular users get no answer: the admin bot is not advertised
    return role


async def _find_user(arg: str) -> User | None:
    arg = arg.strip().lstrip("@")
    async with session_scope() as s:
        if arg.isdigit():
            return await s.get(User, int(arg))
        return (await s.execute(select(User).where(or_(User.username.ilike(arg))))).scalar()


def build_admin_router(c) -> Router:
    r = Router(name="admin")

    @r.message(Command("admin"))
    async def admin_help(message: Message):
        if await _guard(c, message, "users.read"):
            await message.answer(HELP)

    @r.message(Command("panel"))
    async def panel(message: Message):
        if await _guard(c, message, "users.read") and c.settings.webapp_url:
            url = c.settings.webapp_url.rstrip("/") + "/#/admin"
            await message.answer("Админ-панель:", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="Открыть панель", web_app=WebAppInfo(url=url))]]))

    @r.message(Command("stats"))
    async def stats(message: Message):
        if not await _guard(c, message, "users.read"):
            return
        day = utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
        async with session_scope() as s:
            users = (await s.execute(select(func.count()).select_from(User))).scalar_one()
            new = (await s.execute(select(func.count()).select_from(User).where(User.created_at >= day))).scalar_one()
            linked = (await s.execute(select(func.count()).select_from(BrokerAccount))).scalar_one()
            active = (await s.execute(select(func.count()).select_from(TradeSession)
                                      .where(TradeSession.status.in_(ACTIVE)))).scalar_one()
        eff = await c.runtime.effective()
        await message.answer(f"<b>{c.settings.app_name}</b>\nПользователей: {users} (+{new} сегодня)\n"
                             f"Подключили Binodex: {linked}\nАктивных сессий: {active}\n"
                             f"Глобальный стоп: {'ВКЛ' if eff.global_kill_switch else 'выкл'}\nРежим: {c.mode}")

    @r.message(Command("users"))
    async def users_export(message: Message):
        """Everyone who uses the bot as a CSV file: Telegram id, @username, name, Binodex id, dates, tokens."""
        if not await _guard(c, message, "users.read"):
            return
        from aiogram.types import BufferedInputFile

        from ..api.v1.admin import users_csv_bytes
        from ..services.runtime import write_audit
        data, n = await users_csv_bytes()
        await message.answer_document(BufferedInputFile(data, filename=f"binotrade-users-{utcnow():%Y%m%d}.csv"),
                                      caption=f"Пользователей: {n}")
        await write_audit(message.from_user.id, "ADMIN", "users.export", target_type="users", after={"rows": n},
                          via="bot")

    @r.message(Command("user"))
    async def user(message: Message, command: CommandObject):
        if not await _guard(c, message, "users.read") or not command.args:
            return
        u = await _find_user(command.args)
        if u is None:
            await message.answer("Не найден")
            return
        bal = await c.tokens.balance(u.id)
        async with session_scope() as s:
            acc = await s.get(BrokerAccount, (u.id, "binodex"))
        await message.answer(f"ID: <code>{u.id}</code>\n@{u.username or '—'} · {u.first_name or ''}\n"
                             f"Регистрация: {u.created_at:%Y-%m-%d}\nТокены: {bal}\n"
                             f"Binodex: {acc.status if acc else 'не подключён'}\n"
                             f"Блокировка: {'да' if u.is_blocked else 'нет'} · Личный стоп: {'да' if u.kill_switch else 'нет'}")

    @r.message(Command("tokens"))
    async def tokens(message: Message, command: CommandObject):
        role = await _guard(c, message, "tokens.credit")
        if not role:
            return
        parts = (command.args or "").split(maxsplit=2)
        if len(parts) < 3 or not parts[0].isdigit() or not parts[1].lstrip("+-").isdigit():
            await message.answer("Формат: /tokens &lt;id&gt; &lt;+N|-N&gt; &lt;причина&gt;")
            return
        uid, amount, reason = int(parts[0]), int(parts[1]), parts[2]
        if amount == 0:
            return
        if amount < 0 and not can(role, "tokens.debit"):
            await message.answer("Нет права на списание.")
            return
        key = f"bot:{message.message_id}:{secrets.token_hex(4)}"
        try:
            fn = c.tokens.admin_credit if amount > 0 else c.tokens.admin_debit
            res = await fn(message.from_user.id, uid, abs(amount), reason, key)
        except InsufficientTokens as exc:
            await message.answer(f"У пользователя только {exc.balance} ток.")
            return
        await write_audit(message.from_user.id, role, "tokens.credit" if amount > 0 else "tokens.debit",
                          target_type="user", target_id=uid, after={"amount": amount, "balance": res.balance},
                          reason=reason, via="bot")
        await message.answer(f"Готово. Баланс пользователя {uid}: {res.balance}")

    async def _block(message: Message, command: CommandObject, on: bool):
        role = await _guard(c, message, "users.block")
        if not role:
            return
        parts = (command.args or "").split(maxsplit=1)
        if len(parts) < 2 or not parts[0].isdigit():
            await message.answer("Формат: /block &lt;id&gt; &lt;причина&gt;")
            return
        uid, reason = int(parts[0]), parts[1]
        if uid == c.settings.owner_telegram_id:
            await message.answer("Владельца нельзя заблокировать.")
            return
        async with session_scope() as s:
            u = await s.get(User, uid)
            if u is None:
                await message.answer("Не найден")
                return
            u.is_blocked, u.block_reason = on, reason if on else None
        if on:
            await kill_user(uid, True)
        await write_audit(message.from_user.id, role, "user.block" if on else "user.unblock", target_type="user",
                          target_id=uid, after={"blocked": on}, reason=reason, via="bot")
        await message.answer("Заблокирован" if on else "Разблокирован")

    @r.message(Command("block"))
    async def block(message: Message, command: CommandObject):
        await _block(message, command, True)

    @r.message(Command("unblock"))
    async def unblock(message: Message, command: CommandObject):
        await _block(message, command, False)

    @r.message(Command("kill"))
    async def kill(message: Message, command: CommandObject):
        role = await _guard(c, message, "trading.kill_switch")
        if not role:
            return
        parts = (command.args or "").split(maxsplit=1)
        if len(parts) < 2 or parts[0] not in ("on", "off"):
            await message.answer("Формат: /kill on|off &lt;причина&gt;")
            return
        on = parts[0] == "on"
        await c.runtime.set("global_kill_switch", on, actor_id=message.from_user.id, actor_role=role,
                            reason=parts[1], via="bot")
        n = 0
        if on:
            async with session_scope() as s:
                rows = (await s.execute(select(TradeSession).where(TradeSession.status == "running"))).scalars().all()
                for sess in rows:
                    sess.status = "stopping"
                n = len(rows)
        await message.answer(f"Глобальный стоп {'ВКЛЮЧЁН' if on else 'выключен'}. Останавливается сессий: {n}")

    @r.message(Command("userkill"))
    async def userkill(message: Message, command: CommandObject):
        role = await _guard(c, message, "users.kill_switch")
        if not role:
            return
        parts = (command.args or "").split(maxsplit=2)
        if len(parts) < 3 or not parts[0].isdigit() or parts[1] not in ("on", "off"):
            await message.answer("Формат: /userkill &lt;id&gt; on|off &lt;причина&gt;")
            return
        n = await kill_user(int(parts[0]), parts[1] == "on")
        await write_audit(message.from_user.id, role, "user.kill_switch", target_type="user", target_id=parts[0],
                          after={"on": parts[1] == "on"}, reason=parts[2], via="bot")
        await message.answer(f"Готово. Останавливается сессий: {n}")

    @r.message(Command("trading"))
    async def trading(message: Message):
        if not await _guard(c, message, "trading.read"):
            return
        e = await c.runtime.effective()
        await message.answer(f"AUTO TRADE: {'вкл' if e.auto_trading_enabled else 'выкл'}\n"
                             f"REAL: {'вкл' if e.real_trading_enabled else 'выкл'} (адаптер: {'есть' if 'real' in c.adapters else 'нет'})\n"
                             f"Signal Mode: {'вкл' if e.signal_mode_enabled else 'выкл'}\n"
                             f"Глобальный стоп: {'ВКЛ' if e.global_kill_switch else 'выкл'}\n"
                             f"Мин. выплата: {e.min_asset_payout}% · Макс. ставка: ${e.max_stake}\n"
                             f"Дневной лимит убытка: ${e.max_daily_loss} · Сделок за сессию: {e.max_trades_per_session}")

    @r.message(Command("health"))
    async def health(message: Message):
        if not await _guard(c, message, "system.read"):
            return
        try:
            db = await ping()
        except Exception:
            db = False
        bdx = "—"
        if c.catalog is not None:
            bdx = f"каталог {'свежий' if c.catalog.fresh else 'устарел'}, пар {len(c.catalog.all())}"
        await message.answer(f"API: ok\nБД: {'ok' if db else 'ОШИБКА'}\nBinodex: {bdx}\nРежим: {c.mode}")

    @r.message(Command("errors"))
    async def errors(message: Message):
        if not await _guard(c, message, "trading.read"):
            return
        async with session_scope() as s:
            rows = (await s.execute(select(TradeSession).where(TradeSession.stop_reason.in_(
                ("error", "broker_uncertain", "broker_unavailable", "broker_rejected", "unresolved_order")))
                .order_by(TradeSession.id.desc()).limit(10))).scalars().all()
        if not rows:
            await message.answer("Ошибок нет.")
            return
        await message.answer("\n".join(f"#{r.id} user {r.user_id}: {r.stop_reason} · "
                                       f"{r.finished_at:%m-%d %H:%M}" if r.finished_at else f"#{r.id}: {r.stop_reason}"
                                       for r in rows))

    return r
