"""OrderReconciliation: brings every order and trade without a known outcome to a final state.

  * orders `sent` / `unknown` (process died, response lost): asked from the broker with the same
    client_order_id; Opened -> trade recorded; None (proven not created) -> failed; still undecidable -> kept,
    and the user stays blocked from new orders;
  * trades `pending` after expiry: one history lookup per round (try_settle); results applied idempotently.
Safe to run repeatedly and concurrently with nothing else trading (single executor, see workers/runner.py).
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Callable

from ..brokers.base import BrokerAdapter, BrokerError, BrokerUncertain
from .ports import TradingStore

log = logging.getLogger("trading.reconcile")


class OrderReconciliation:
    def __init__(self, store: TradingStore, adapters: dict[str, BrokerAdapter],
                 clock: Callable[[], datetime] | None = None) -> None:
        self.store = store
        self.adapters = adapters
        self.clock = clock or (lambda: datetime.now(timezone.utc))

    def adapter_for(self, broker_mode: str) -> BrokerAdapter | None:
        for a in self.adapters.values():
            if a.name == broker_mode:
                return a
        return None

    async def resolve_orders(self, *, user_id: int | None = None, session_id: int | None = None) -> dict:
        out = {"confirmed": 0, "failed": 0, "undecided": 0}
        for o in await self.store.open_orders(user_id, session_id=session_id):
            if o.status == "pending":
                if o.signal_id is None and o.managed_by is None:
                    # auto order created but never marked `sent`: the broker call did not happen
                    await self.store.set_order(o.id, status="failed", error="not sent (process stopped)")
                    out["failed"] += 1
                continue                      # queued signal / managed order: executed by the engine loops
            adapter = self.adapter_for(o.broker_mode)
            if adapter is None:
                out["undecided"] += 1
                continue
            try:
                opened = await adapter.recover(o.user_id, o.client_order_id)
            except (BrokerUncertain, BrokerError) as exc:
                log.info("order %s still undecided: %s", o.client_order_id, exc)
                out["undecided"] += 1
                continue
            if opened is None:
                await self.store.set_order(o.id, status="failed", error="not created (broker history)")
                out["failed"] += 1
            else:
                await self.store.set_order(o.id, status="confirmed", broker_ref=opened.ref)
                if await self.store.trade_by_order(o.id) is None:
                    await self.store.record_trade(o, opened, "managed" if o.managed_by else "signal" if o.signal_id else "auto")
                    if o.session_id:
                        await self.store.add_event(o.session_id, "recovered",
                                                   f"Сделка {o.symbol} #{opened.ref} найдена у брокера после сбоя — учтена")
                out["confirmed"] += 1
        return out

    async def settle_pending(self, *, session_id: int | None = None, orphans_only: bool = True) -> int:
        """One lookup per expired pending trade. Returns the number of trades settled."""
        now = self.clock()
        done = 0
        for t in await self.store.pending_trades(session_id=session_id, orphans_only=orphans_only):
            if now < t.expires_at:
                continue
            adapter = self.adapter_for(t.broker_mode)
            if adapter is None:
                continue
            try:
                settled = await adapter.try_settle(t.user_id, t.broker_ref)
            except (BrokerError, BrokerUncertain) as exc:
                log.info("trade %s: %s", t.broker_ref, exc)
                continue
            if settled is not None and await self.store.apply_result(t.id, settled):
                done += 1
                if t.session_id:
                    await self.store.add_event(t.session_id, "recovered", f"Результат сделки #{t.broker_ref} получен")
        return done
