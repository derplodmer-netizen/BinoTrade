"""PostgreSQL TokenStore: balance row locked FOR UPDATE, ledger row inserted in the same transaction,
unique idempotency_key guarantees each business event is applied once even under concurrent retries."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError

from ..core.db import session_scope
from ..models import TokenBalance, TokenLedger
from ..tokens.service import KINDS, InsufficientTokens, LedgerResult, TokenRuleError


class SqlTokenStore:
    async def apply(self, user_id, delta, kind, key, *, reason=None, ref_type=None, ref_id=None, actor_id=None):
        if kind not in KINDS:
            raise TokenRuleError(f"unknown kind {kind}")
        try:
            async with session_scope() as s:
                done = (await s.execute(select(TokenLedger.id).where(TokenLedger.idempotency_key == key))).scalar()
                if done is not None:
                    bal = (await s.execute(select(TokenBalance.balance).where(TokenBalance.user_id == user_id))).scalar()
                    return LedgerResult(False, int(bal or 0), done)
                await s.execute(pg_insert(TokenBalance).values(user_id=user_id, balance=0)
                                .on_conflict_do_nothing(index_elements=["user_id"]))
                row = (await s.execute(select(TokenBalance).where(TokenBalance.user_id == user_id)
                                       .with_for_update())).scalar_one()
                new = int(row.balance) + int(delta)
                if new < 0:
                    raise InsufficientTokens(int(row.balance), -int(delta))
                row.balance = new
                entry = TokenLedger(user_id=user_id, delta=delta, balance_after=new, kind=kind, reason=reason,
                                    idempotency_key=key, ref_type=ref_type, ref_id=ref_id, actor_id=actor_id)
                s.add(entry)
                await s.flush()
                return LedgerResult(True, new, entry.id)
        except IntegrityError:
            # a concurrent request with the same key won the race: report it as already applied
            async with session_scope() as s:
                done = (await s.execute(select(TokenLedger.id).where(TokenLedger.idempotency_key == key))).scalar()
                bal = (await s.execute(select(TokenBalance.balance).where(TokenBalance.user_id == user_id))).scalar()
            if done is None:
                raise
            return LedgerResult(False, int(bal or 0), done)

    async def balance(self, user_id):
        async with session_scope() as s:
            bal = (await s.execute(select(TokenBalance.balance).where(TokenBalance.user_id == user_id))).scalar()
        return int(bal or 0)

    async def has_key(self, key):
        async with session_scope() as s:
            return (await s.execute(select(TokenLedger.id).where(TokenLedger.idempotency_key == key))).scalar() is not None
