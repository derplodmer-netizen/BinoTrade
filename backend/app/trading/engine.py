"""TradingEngine: facade over SessionManager, ExecutionManager and OrderReconciliation.

Runs ONLY in the executor process (worker, or the API process when RUN_WORKER_IN_API=true) that holds the
PostgreSQL advisory lock — one process sends orders, so two instances can never trade the same session.
The API never calls a broker to open a trade: it writes intents (session `running`, signal order `pending`)
and this engine executes them.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from typing import Awaitable, Callable

from ..brokers.base import BrokerAdapter
from ..core.runtime_rules import Effective
from .execution import ExecutionManager
from .ports import TradingStore
from .reconciliation import OrderReconciliation
from .scanner import AssetScanner
from .session_manager import SessionManager, reason_text

log = logging.getLogger("trading.engine")

SessionEnd = Callable[[int, str], Awaitable[None]]
SignalDone = Callable[[str, str, str], Awaitable[None]]     # signal_id, status, message


class TradingEngine:
    def __init__(self, store: TradingStore, adapters: dict[str, BrokerAdapter],
                 rules: Callable[[], Awaitable[Effective]], real_allowed: Callable[[int], Awaitable[bool]],
                 *, clock: Callable[[], datetime] | None = None, sleep=asyncio.sleep,
                 scan_interval: float = 15.0) -> None:
        self.store = store
        self.adapters = adapters                       # account -> adapter: demo / real / mock
        self.rules = rules
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.execution = ExecutionManager(store, rules, real_allowed, self.clock)
        self.reconcile = OrderReconciliation(store, adapters, self.clock)
        self.sessions = SessionManager(store, self.execution, self.reconcile, AssetScanner(), rules,
                                       self.clock, sleep, scan_interval=scan_interval)
        self._tasks: dict[int, asyncio.Task] = {}
        self.on_session_end: SessionEnd | None = None
        self.on_signal_done: SignalDone | None = None
        self.on_managed_done = None                 # async (order, status, message) -> None

    # ------------------------------------------------------------------ sessions
    def running(self) -> list[int]:
        return list(self._tasks)

    def spawn(self, session_id: int) -> bool:
        if session_id in self._tasks:
            return False
        task = asyncio.create_task(self._run(session_id), name=f"session-{session_id}")
        self._tasks[session_id] = task
        task.add_done_callback(lambda _t: self._tasks.pop(session_id, None))
        return True

    async def pick_up(self) -> int:
        """Start tasks for sessions that are running in the database but not here (new or after restart)."""
        n = 0
        for sid in await self.store.active_session_ids():
            if self.spawn(sid):
                n += 1
        return n

    async def stop_all(self, why: str) -> int:
        ids = await self.store.active_session_ids()
        for sid in ids:
            s = await self.store.get_session(sid)
            if s and s.status == "running":
                await self.store.set_session(sid, status="stopping")
                await self.store.add_event(sid, "stop_requested", why)
        return len(ids)

    async def shutdown(self) -> None:
        for t in list(self._tasks.values()):
            t.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks.values(), return_exceptions=True)

    async def _run(self, session_id: int) -> None:
        try:
            s = await self.store.get_session(session_id)
            if s is None or s.status not in ("running", "stopping"):
                return
            adapter = self.adapters.get(s.account)
            if adapter is None or adapter.name != s.broker_mode:
                reason = "unknown_account"
            else:
                reason = await self.sessions.run(session_id, adapter)
        except asyncio.CancelledError:
            log.info("session %s task cancelled (shutdown); it resumes on the next start", session_id)
            raise
        except Exception:
            log.exception("session %s crashed", session_id)
            reason = "error"
        await self.finish(session_id, reason)

    async def finish(self, session_id: int, reason: str) -> None:
        s = await self.store.get_session(session_id)
        if s is None or s.status in ("finished", "stopped", "failed", "expired"):
            return
        status = {"completed": "finished", "max_trades": "finished", "session_time": "finished",
                  "error": "failed"}.get(reason, "stopped")
        await self.store.set_session(session_id, status=status, stop_reason=reason, finished_at=self.clock())
        await self.store.add_event(session_id, "end", reason_text(reason))
        log.info("session %s ended: %s", session_id, reason)
        if self.on_session_end:
            try:
                await self.on_session_end(session_id, reason)
            except Exception:
                log.exception("session end hook failed")

    # ------------------------------------------------------------------ signal orders (user accepted a signal)
    async def process_signal_orders(self) -> int:
        done = 0
        for o in await self.store.queued_signal_orders():
            ok, why = await self.store.signal_executable(o.signal_id, self.clock())
            adapter = self.adapters.get(o.account)
            if not ok or adapter is None:
                msg = why if not ok else "Счёт недоступен"
                await self.store.set_order(o.id, status="failed", error=f"signal:{msg}")
                await self.store.mark_signal(o.signal_id, "EXPIRED" if "истёк" in msg else "CANCELLED", msg)
                await self._signal_done(o.signal_id, "failed", msg)
                continue
            res = await self.execution.execute(adapter, o, source="signal")
            if res.status == "opened":
                await self.store.mark_signal(o.signal_id, "EXECUTED", f"broker ref {res.opened.ref}")
                await self._signal_done(o.signal_id, "opened", f"Сделка открыта: {o.symbol} {o.direction.upper()} ${o.stake}")
            else:
                await self.store.mark_signal(o.signal_id, "CANCELLED", res.message)
                await self._signal_done(o.signal_id, res.status, res.message)
            done += 1
        return done

    # ------------------------------------------------------------------ managed orders (admin trades for a user)
    async def process_managed_orders(self) -> int:
        done = 0
        for o in await self.store.queued_managed_orders():
            adapter = self.adapters.get(o.account)
            if adapter is None:
                await self.store.set_order(o.id, status="failed", error="account unavailable")
                await self._managed_done(o, "failed", "Счёт недоступен")
                continue
            res = await self.execution.execute(adapter, o, source="managed")
            await self._managed_done(o, res.status, res.message or "")
            done += 1
        return done

    async def _managed_done(self, order, status: str, message: str) -> None:
        if self.on_managed_done:
            try:
                await self.on_managed_done(order, status, message)
            except Exception:
                log.exception("managed hook failed")

    async def _signal_done(self, signal_id: str, status: str, message: str) -> None:
        if self.on_signal_done:
            try:
                await self.on_signal_done(signal_id, status, message)
            except Exception:
                log.exception("signal hook failed")

    # ------------------------------------------------------------------ background rounds
    async def reconcile_round(self) -> dict:
        orders = await self.reconcile.resolve_orders()
        settled = await self.reconcile.settle_pending(orphans_only=True)
        return {**orders, "settled": settled}
