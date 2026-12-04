"""Executor: the only process that sends orders to brokers.

Leadership: a PostgreSQL advisory lock held on a dedicated connection. A second worker (or an API replica
with RUN_WORKER_IN_API=true) waits in standby and takes over if the leader dies — two executors never run
at the same time, so a session or a signal order can never be executed twice by two processes.

Loops: pick up sessions · execute accepted signal orders · reconcile orders/trades · expire signals ·
send notifications · Binodex quote feed · signal alerts · heartbeat.
"""
from __future__ import annotations

import asyncio
import logging
import time

from sqlalchemy import select, text

from ..core.db import engine as db_engine
from ..core.db import session_scope
from ..models import SystemSetting, TradeSession, User, UserSettings, utcnow
from ..services import managed as managed_svc
from ..services import signals as signal_svc
from ..services.misc import notify
from ..services.sessions import report_text
from ..services.users import add_activity

log = logging.getLogger("worker")
LOCK_KEY = 4_206_771_337


class Runner:
    def __init__(self, c, bots=None) -> None:
        self.c = c
        self.bots = bots
        self._tasks: list[asyncio.Task] = []
        self._lock_conn = None
        self.leader = False
        self._stop = asyncio.Event()

    # ------------------------------------------------------------------ leadership
    async def acquire(self) -> None:
        while not self._stop.is_set():
            conn = await db_engine().connect()
            got = (await conn.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": LOCK_KEY})).scalar()
            if got:
                self._lock_conn, self.leader = conn, True
                log.info("executor lock acquired: this process sends orders")
                return
            await conn.close()
            log.info("another executor holds the lock; standby")
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=10)
            except asyncio.TimeoutError:
                pass

    async def lock_alive(self) -> bool:
        try:
            await self._lock_conn.execute(text("SELECT 1"))
            return True
        except Exception:
            return False

    # ------------------------------------------------------------------ lifecycle
    async def start(self) -> None:
        self._tasks.append(asyncio.create_task(self._main(), name="executor"))

    async def stop(self) -> None:
        self._stop.set()
        if self.c.feed is not None:
            self.c.feed.stop()
        if self.c.engine is not None:
            await self.c.engine.shutdown()
        for t in self._tasks:
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        if self._lock_conn is not None:
            try:
                await self._lock_conn.close()
            except Exception:
                pass

    async def _main(self) -> None:
        from ..container import build_engine
        await self.acquire()
        if self._stop.is_set():
            return
        eng = build_engine(self.c)
        eng.on_session_end = self.session_ended
        eng.on_signal_done = self.signal_done
        eng.on_managed_done = managed_svc.on_done
        loops = [self._every(2, eng.pick_up, "pick_up"), self._every(1, eng.process_signal_orders, "signals"),
                 self._every(1, eng.process_managed_orders, "managed"),
                 self._every(30, eng.reconcile_round, "reconcile"), self._every(5, signal_svc.expire_old, "expire"),
                 self._every(10, self.heartbeat, "heartbeat"), self._every(30, self.sync_catalog, "catalog_sync")]
        if self.bots is not None:
            from ..bot.setup import send_queued
            loops.append(self._every(2, lambda: send_queued(self.c, self.bots), "notify"))
            loops.append(self._every(120, self.signal_alerts, "alerts"))
        if self.c.feed is not None:
            loops.append(self.c.feed.run())
        self._tasks.extend(asyncio.create_task(x) for x in loops)
        while not self._stop.is_set():
            await asyncio.sleep(15)
            if not await self.lock_alive():
                log.critical("executor lock connection lost: stopping trading in this process")
                await eng.shutdown()
                self.leader = False
                return

    async def _every(self, sec: float, fn, name: str) -> None:
        while not self._stop.is_set():
            try:
                await fn()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("worker loop %s failed", name)
            await asyncio.sleep(sec)

    # ------------------------------------------------------------------ periodic jobs
    async def heartbeat(self) -> None:
        running = self.c.engine.running() if self.c.engine else []
        async with session_scope() as s:
            row = await s.get(SystemSetting, "_worker_heartbeat")
            value = {"v": {"ts": time.time(), "sessions": len(running), "leader": self.leader}}
            if row is None:
                s.add(SystemSetting(key="_worker_heartbeat", value=value))
            else:
                row.value = value

    async def sync_catalog(self) -> None:
        if self.c.catalog is None:
            return
        eff = await self.c.runtime.effective()
        self.c.catalog.min_payout = eff.min_asset_payout
        self.c.catalog.disabled = set(eff.disabled_assets)

    # ------------------------------------------------------------------ engine hooks
    async def session_ended(self, session_id: int, reason: str) -> None:
        async with session_scope() as s:
            sess = await s.get(TradeSession, session_id)
            if sess is None:
                return
            user_id, trades, charged, key = sess.user_id, sess.wins + sess.losses + sess.refunds, \
                sess.tokens_charged, sess.idempotency_key
            report = report_text(self.c.settings.app_name, sess)
        # No trade at all and the user did not stop it himself -> the session fee is returned.
        if trades == 0 and reason not in ("user", "user_kill_switch") and charged:
            await self.c.tokens.refund(user_id, charged, "auto_trade", key, f"session {session_id} ended without trades")
            report += f"\n\nСессия завершилась без сделок — {charged} ток. возвращены."
        await notify(user_id, "session_report", report, f"session_report:{session_id}",
                     {"route": "stats", "button": "Открыть статистику"})
        await add_activity("session_end", "{who} завершил торговую сессию", user_id=user_id,
                           is_demo=self.c.settings.mock_mode)
        async with session_scope() as s:
            sess = await s.get(TradeSession, session_id)
            sess.notified = True

    async def signal_done(self, signal_id: str, status: str, message: str) -> None:
        from ..models import Signal
        async with session_scope() as s:
            sig = await s.get(Signal, signal_id)
            if sig is None or sig.user_id is None:
                return
            user_id, cost = sig.user_id, sig.tokens_charged
        if status != "opened" and cost:
            await self.c.tokens.refund(user_id, cost, "signal", signal_id, f"signal not executed: {message[:100]}")
            message += f" Токены ({cost}) возвращены."
        await notify(user_id, "signal_result", message, f"signal_exec:{signal_id}", {"route": "options"})

    async def signal_alerts(self) -> None:
        """For users who enabled alerts: one message when the scanner finds a real signal (max 1 per 10 min).
        The alert does not open or reserve anything: the user requests a fresh signal in the app."""
        eff = await self.c.runtime.effective()
        if not eff.signal_mode_enabled or self.c.market is None or eff.global_kill_switch:
            return
        from ..models import BrokerAccount
        q = (select(UserSettings.user_id).join(User, User.id == UserSettings.user_id)
             .where(UserSettings.signal_alerts.is_(True), User.is_blocked.is_(False), User.bot_blocked.is_(False)))
        if self.c.settings.access_requires_referral and not self.c.settings.mock_mode:
            # referral-only access: alerts go only to users registered through the partner link
            q = q.join(BrokerAccount, (BrokerAccount.user_id == User.id) & (BrokerAccount.broker == "binodex")) \
                 .where(BrokerAccount.is_partner_client.is_(True))
        async with session_scope() as s:
            users = list((await s.execute(q)).scalars())
        if not users:
            return
        from ..trading.scanner import AssetScanner, filter_assets
        assets = await self.c.market.assets(None, eff.default_expiry, eff.min_asset_payout)
        cands = filter_assets(assets, min_payout=eff.min_asset_payout, expiry_sec=eff.default_expiry,
                              disabled=eff.disabled_assets)
        best, _, _ = await AssetScanner().best(self.c.market, cands, eff.default_expiry, int(time.time() * 1000))
        if best is None:
            return
        bucket = int(time.time() // 600)
        text_ = (f"Сканер нашёл сигнал: <b>{best.asset.symbol}</b> {best.signal.direction.upper()}, "
                 f"выплата {best.asset.payout}%, риск {best.signal.risk}.\n"
                 f"Открой Signal Mode, чтобы получить актуальный анализ (сигнал действует {eff.signal_decision_window} с).")
        photo = None
        if self.c.partner is not None and self.bots is not None:
            photo = await self.c.partner.chart_snapshot(best.asset.symbol, best.asset.is_otc,
                                                       expiry_sec=eff.default_expiry)
        for uid in users[:500]:
            dedupe = f"alert:{uid}:{bucket}"
            if photo is not None and await self._send_photo(uid, photo, text_, dedupe):
                continue
            await notify(uid, "signal_alert", text_, dedupe, {"route": "options", "optional": True})

    async def _send_photo(self, uid: int, photo: bytes, caption: str, dedupe: str) -> bool:
        """Send the alert with the chart picture and record it as sent; False -> the caller queues plain text."""
        from aiogram.types import BufferedInputFile
        from sqlalchemy.dialects.postgresql import insert as pg_insert

        from ..bot.setup import open_app_keyboard
        from ..models import Notification
        async with session_scope() as s:
            res = await s.execute(pg_insert(Notification).values(
                user_id=uid, kind="signal_alert", text=caption, payload={"photo": True}, dedupe_key=dedupe,
                status="sending").on_conflict_do_nothing(index_elements=["dedupe_key"]))
            if not res.rowcount:
                return True                       # already delivered in this 10-minute window
        try:
            await self.bots.user.send_photo(uid, BufferedInputFile(photo, "chart.png"), caption=caption,
                                            reply_markup=open_app_keyboard(self.c, "options", "Открыть Signal Mode"))
            status = "sent"
        except Exception as exc:
            log.info("alert photo to %s: %s", uid, type(exc).__name__)
            status = "queued"                     # the regular sender delivers it as text
        async with session_scope() as s:
            n = (await s.execute(select(Notification).where(Notification.dedupe_key == dedupe))).scalar()
            n.status = status
            if status == "sent":
                n.sent_at = utcnow()
        return True


async def main() -> None:
    """Standalone worker process: `python -m app.workers.runner`."""
    import signal as _signal

    from ..container import build_container
    from ..core.config import get_settings
    from ..core.db import dispose, init_engine
    from ..core.logging_setup import setup_logging

    s = get_settings()
    setup_logging(s.log_level)
    problems = s.production_problems()
    if problems:
        raise SystemExit("unsafe configuration: " + "; ".join(problems))
    init_engine(s.database_url)
    c = build_container(s)
    bots = None
    if s.bot_token:
        from ..bot.setup import Bots
        bots = Bots(c)
    runner = Runner(c, bots)
    await runner.start()
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (_signal.SIGTERM, _signal.SIGINT):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:
            pass
    await stop.wait()
    await runner.stop()
    if bots:
        await bots.close()
    await c.aclose()
    await dispose()


if __name__ == "__main__":
    asyncio.run(main())
