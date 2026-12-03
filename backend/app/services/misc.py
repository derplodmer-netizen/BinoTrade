"""Activity ticker, notifications queue, deposit bonuses."""
from __future__ import annotations

import logging
import random
import re
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from ..core.db import session_scope
from ..core.masking import mask_name
from ..models import ActivityEvent, DepositEvent, Notification, User, utcnow

log = logging.getLogger("misc")

# Example lines for an empty ticker. Always sent with is_demo=True (the app shows a "Пример" label next to them),
# never mention money or results, and use a masked name with a letter picked from the alphabet.
DEMO_TEMPLATES = [
    ("signal", "{who} получил сигнал {sym}"),
    ("broker_linked", "{who} подключил Binodex"),
    ("signup", "{who} присоединился к BinoTrade"),
    ("session_start", "{who} запустил автоторговлю"),
    ("session_end", "{who} завершил сессию автоторговли"),
]
DEMO_FILL_TO = 8
DEMO_MIN_EXAMPLES = 5        # with examples on, always mix in at least this many
DEMO_LETTERS = "АБВГДЕЖЗИКЛМНОПРСТУФХЦЧШЭЮЯ"
OLD_LABEL = re.compile(r"Трейдер •••\d")
DEMO_SYMBOLS = ["EUR/USD", "GBP/USD", "BTC", "USD/JPY", "AUD/CAD"]


async def activity_feed(limit: int = 20, with_demo: bool = False) -> list[dict]:
    """Real events from the database (already anonymised). Demo events, if requested, are clearly marked
    is_demo=True, never claim profits and never look like a real user."""
    async with session_scope() as s:
        rows = (await s.execute(select(ActivityEvent).where(ActivityEvent.created_at > utcnow() - timedelta(days=2))
                                .order_by(ActivityEvent.id.desc()).limit(limit))).scalars().all()
        # events written before names were masked as "А*****" carry "Трейдер •••7": rewrite them on the way out
        ids = {r.user_id for r in rows if r.user_id is not None and OLD_LABEL.search(r.text)}
        users = {u.id: u for u in (await s.execute(select(User).where(User.id.in_(ids)))).scalars()} if ids else {}

    def text_of(r) -> str:
        u = users.get(r.user_id)
        return OLD_LABEL.sub(mask_name(u.first_name or u.username), r.text) if u else r.text

    out = [{"id": r.id, "kind": r.kind, "text": text_of(r), "is_demo": r.is_demo, "at": r.created_at.isoformat()}
           for r in rows]
    # one person should not fill the whole line: keep at most 2 latest events per user
    per_user: dict[int, int] = {}
    kept = []
    for r, item in zip(rows, out):
        if r.user_id is not None:
            per_user[r.user_id] = per_user.get(r.user_id, 0) + 1
            if per_user[r.user_id] > 2:
                continue
        kept.append(item)
    out = kept
    if with_demo:
        rnd = random.Random(int(utcnow().timestamp()) // 60)
        examples = []
        for i in range(max(DEMO_MIN_EXAMPLES, DEMO_FILL_TO - len(out))):
            kind, tpl = rnd.choice(DEMO_TEMPLATES)
            who = rnd.choice(DEMO_LETTERS) + "*" * rnd.randint(3, 7)
            examples.append({"id": -(i + 1), "kind": kind, "text": tpl.format(who=who, sym=rnd.choice(DEMO_SYMBOLS)),
                             "is_demo": True, "at": utcnow().isoformat()})
        # interleave: real, example, real, example ...
        mixed = []
        for i in range(max(len(out), len(examples))):
            mixed += out[i:i + 1] + examples[i:i + 1]
        out = mixed
    return out


async def notify(user_id: int, kind: str, text: str, dedupe_key: str, payload: dict | None = None) -> bool:
    """Queue a Telegram message once per dedupe_key; the worker sends it."""
    async with session_scope() as s:
        res = await s.execute(pg_insert(Notification).values(user_id=user_id, kind=kind, text=text,
                                                             payload=payload or {}, dedupe_key=dedupe_key)
                              .on_conflict_do_nothing(index_elements=["dedupe_key"]))
        return bool(res.rowcount)


class DepositError(Exception):
    def __init__(self, code: str, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


def deposit_tokens(amount, per_usd: int, flat: int) -> int:
    """Tokens for one confirmed deposit: `per_usd` for every whole USD plus a flat bonus."""
    usd = int(amount) if isinstance(amount, (int, float)) and not isinstance(amount, bool) and amount > 0 else 0
    return usd * max(0, per_usd) + max(0, flat)


async def confirm_deposit(c, user_id: int, payment_id: int) -> dict:
    """The payment id comes from a browser event (untrusted). The payment itself is read from Binodex
    (GET /broker/user/payments/:id) with the user's own token; tokens are credited once per payment."""
    if c.accounts is None:
        raise DepositError("unavailable", "Binodex не подключён", 503)
    eff = await c.runtime.effective()
    from ..brokers.binodex.errors import BinoDexError
    try:
        token = await c.accounts.access_token(user_id)
        payment = await c.binodex_client.get_payment(token, payment_id)
    except BinoDexError as exc:
        raise DepositError("binodex_error", exc.message, 502) from exc
    if payment is None:
        raise DepositError("not_found", "Платёж не найден", 404)
    ok = payment.get("type") == "deposit" and payment.get("status") == "completed"
    amount = payment.get("sum")
    tokens = deposit_tokens(amount, eff.deposit_tokens_per_usd, eff.deposit_bonus_tokens) if ok else 0
    async with session_scope() as s:
        await s.execute(pg_insert(DepositEvent).values(
            user_id=user_id, broker="binodex", payment_id=int(payment["id"]),
            amount=Decimal(str(amount)) if isinstance(amount, (int, float)) else None,
            status=str(payment.get("status")), tokens=tokens).on_conflict_do_update(
            index_elements=["broker", "payment_id"], set_={"status": str(payment.get("status"))}))
    credited = 0
    if ok and tokens > 0:
        res = await c.tokens.deposit_bonus(user_id, "binodex", int(payment["id"]), tokens)
        credited = tokens if res and res.applied else 0
    return {"confirmed": ok, "status": payment.get("status"), "tokens_credited": credited}
