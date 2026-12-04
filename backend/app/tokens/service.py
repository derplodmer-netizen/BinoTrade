"""Internal BinoTrade tokens: an in-app unit to pay for features. Not a cryptocurrency, not a financial asset.

Rules enforced here and by the store:
  * the balance never changes without a ledger row (same DB transaction, balance row locked);
  * every business event has a deterministic idempotency key -> it is counted once, however many times
    it is retried (double credit and double spending are impossible);
  * the balance never goes below zero (InsufficientTokens, plus a CHECK constraint in PostgreSQL);
  * a refund is possible only for an existing spend with the same reference, once.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

KINDS = ("welcome", "referral", "admin_credit", "admin_debit", "promo", "deposit", "spend", "refund", "action")


class InsufficientTokens(Exception):
    def __init__(self, balance: int, needed: int) -> None:
        super().__init__(f"need {needed} tokens, have {balance}")
        self.balance, self.needed = balance, needed


class TokenRuleError(ValueError):
    pass


@dataclass(frozen=True)
class LedgerResult:
    applied: bool              # False = this idempotency key was already used (nothing changed)
    balance: int
    entry_id: int | None


class TokenStore(Protocol):
    async def apply(self, user_id: int, delta: int, kind: str, key: str, *, reason: str | None = None,
                    ref_type: str | None = None, ref_id: str | None = None,
                    actor_id: int | None = None) -> LedgerResult: ...
    async def balance(self, user_id: int) -> int: ...
    async def has_key(self, key: str) -> bool: ...


def _positive(amount: int) -> int:
    if not isinstance(amount, int) or isinstance(amount, bool) or amount <= 0:
        raise TokenRuleError("amount must be a positive integer")
    return amount


class TokenService:
    def __init__(self, store: TokenStore) -> None:
        self.store = store

    async def balance(self, user_id: int) -> int:
        return await self.store.balance(user_id)

    # ------------------------------------------------------------------ credits
    async def welcome(self, user_id: int, amount: int) -> LedgerResult | None:
        if amount <= 0:
            return None
        return await self.store.apply(user_id, amount, "welcome", f"welcome:{user_id}", reason="Welcome bonus")

    async def referral_reward(self, referrer_id: int, referred_id: int, referral_id: int, event: str,
                              amount: int) -> LedgerResult | None:
        if referrer_id == referred_id:
            raise TokenRuleError("self referral")
        if amount <= 0:
            return None
        return await self.store.apply(referrer_id, amount, "referral", f"referral:{referral_id}:{event}",
                                      reason=f"Referral bonus ({event})", ref_type="referral", ref_id=str(referral_id))

    async def deposit_bonus(self, user_id: int, broker: str, payment_id: int, amount: int) -> LedgerResult | None:
        if amount <= 0:
            return None
        return await self.store.apply(user_id, amount, "deposit", f"deposit:{broker}:{payment_id}",
                                      reason="Bonus for a confirmed deposit", ref_type="payment", ref_id=str(payment_id))

    async def deposit_bonus_nth(self, user_id: int, external_user_id: int, n: int, amount: int) -> LedgerResult | None:
        """Bonus for the n-th lifetime deposit of a Binodex account (counted by payments/summary): once per n."""
        if amount <= 0:
            return None
        return await self.store.apply(user_id, amount, "deposit", f"deposit:binodex:n:{external_user_id}:{n}",
                                      reason=f"Bonus for deposit #{n}", ref_type="deposit_n", ref_id=f"{external_user_id}:{n}")

    async def deposit_welcome(self, user_id: int, external_user_id: int, amount: int) -> LedgerResult | None:
        """Welcome bonus for a small first deposit: once per Binodex account, whatever the deposit number."""
        if amount <= 0:
            return None
        return await self.store.apply(user_id, amount, "deposit", f"deposit:binodex:welcome:{external_user_id}",
                                      reason="Welcome deposit bonus", ref_type="deposit_welcome", ref_id=str(external_user_id))

    async def promo(self, user_id: int, campaign: str, amount: int) -> LedgerResult:
        return await self.store.apply(user_id, _positive(amount), "promo", f"promo:{campaign}:{user_id}",
                                      reason=f"Promo {campaign}", ref_type="promo", ref_id=campaign)

    async def admin_credit(self, actor_id: int, user_id: int, amount: int, reason: str, request_key: str) -> LedgerResult:
        if not reason or not reason.strip():
            raise TokenRuleError("reason is required")
        return await self.store.apply(user_id, _positive(amount), "admin_credit", f"admin:{actor_id}:{request_key}",
                                      reason=reason.strip()[:500], actor_id=actor_id)

    async def admin_debit(self, actor_id: int, user_id: int, amount: int, reason: str, request_key: str) -> LedgerResult:
        if not reason or not reason.strip():
            raise TokenRuleError("reason is required")
        return await self.store.apply(user_id, -_positive(amount), "admin_debit", f"admin:{actor_id}:{request_key}",
                                      reason=reason.strip()[:500], actor_id=actor_id)

    # ------------------------------------------------------------------ spending
    async def spend(self, user_id: int, amount: int, feature: str, ref: str) -> LedgerResult:
        """Charge for a feature use identified by `ref` (signal id, session key...). Raises InsufficientTokens."""
        if amount == 0:
            return LedgerResult(True, await self.store.balance(user_id), None)
        return await self.store.apply(user_id, -_positive(amount), "spend", f"spend:{feature}:{ref}",
                                      reason=f"{feature}", ref_type=feature, ref_id=ref)

    async def refund(self, user_id: int, amount: int, feature: str, ref: str, reason: str) -> LedgerResult | None:
        if amount <= 0 or not await self.store.has_key(f"spend:{feature}:{ref}"):
            return None
        return await self.store.apply(user_id, amount, "refund", f"refund:{feature}:{ref}", reason=reason,
                                      ref_type=feature, ref_id=ref)


class MemoryTokenStore:
    """Same semantics as the SQL store; for tests."""

    def __init__(self) -> None:
        self.balances: dict[int, int] = {}
        self.ledger: list[dict] = []
        self.keys: dict[str, int] = {}

    async def apply(self, user_id, delta, kind, key, *, reason=None, ref_type=None, ref_id=None, actor_id=None):
        if kind not in KINDS:
            raise TokenRuleError(f"unknown kind {kind}")
        if key in self.keys:
            return LedgerResult(False, self.balances.get(user_id, 0), self.keys[key])
        bal = self.balances.get(user_id, 0)
        if bal + delta < 0:
            raise InsufficientTokens(bal, -delta)
        bal += delta
        self.balances[user_id] = bal
        entry = {"id": len(self.ledger) + 1, "user_id": user_id, "delta": delta, "balance_after": bal, "kind": kind,
                 "key": key, "reason": reason, "ref_type": ref_type, "ref_id": ref_id, "actor_id": actor_id}
        self.ledger.append(entry)
        self.keys[key] = entry["id"]
        return LedgerResult(True, bal, entry["id"])

    async def balance(self, user_id):
        return self.balances.get(user_id, 0)

    async def has_key(self, key):
        return key in self.keys


# ------------------------------------------------------------------ deposit tiers
def parse_tiers(spec: str) -> list[tuple[int, int]]:
    """'50:20,100:60' -> [(50, 20), (100, 60)], ascending by the minimum deposit; bad items are skipped."""
    out = []
    for item in (spec or "").split(","):
        lo, _, tokens = item.strip().partition(":")
        try:
            lo_i, t_i = int(lo), int(tokens)
        except ValueError:
            continue
        if lo_i > 0 and t_i >= 0:
            out.append((lo_i, t_i))
    return sorted(set(out))


def tokens_for_deposit(amount_usd: float, tiers: list[tuple[int, int]]) -> int:
    best = 0
    for lo, tokens in tiers:
        if amount_usd >= lo:
            best = tokens
    return best


def split_new_deposits(new_count: int, total_delta: float | None, last_sum: float | None) -> list[float | None]:
    """Amounts of the deposits made since the last reading. The summary gives the lifetime total and the last
    deposit's sum: one new deposit = its sum; several = the last one exactly, the others share the rest equally.
    None for an amount that cannot be known (no totals in the response)."""
    if new_count <= 0:
        return []
    if total_delta is None or total_delta <= 0:
        return [None] * new_count
    if new_count == 1:
        return [float(last_sum) if last_sum else float(total_delta)]
    last = float(last_sum) if last_sum and last_sum <= total_delta else total_delta / new_count
    rest = max(0.0, total_delta - last) / (new_count - 1)
    return [rest] * (new_count - 1) + [last]
