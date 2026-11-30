"""User statistics from CONFIRMED trades only (result != pending). DEMO, REAL, MOCK and signal trades are
reported separately and never summed together."""
from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from sqlalchemy import case, func, select

from ..core.db import session_scope
from ..models import Signal, Trade, TradeSession, utcnow

FINAL = ("win", "loss", "refund")


async def _block(user_id: int, account: str | None, source: str | None, since=None) -> dict:
    q = select(
        func.count().label("trades"),
        func.coalesce(func.sum(case((Trade.result == "win", 1), else_=0)), 0).label("wins"),
        func.coalesce(func.sum(case((Trade.result == "loss", 1), else_=0)), 0).label("losses"),
        func.coalesce(func.sum(case((Trade.result == "refund", 1), else_=0)), 0).label("refunds"),
        func.coalesce(func.sum(Trade.pnl), 0).label("pnl"),
        func.coalesce(func.avg(Trade.stake), 0).label("avg_stake"),
        func.coalesce(func.max(Trade.pnl), 0).label("best"),
        func.coalesce(func.min(Trade.pnl), 0).label("worst"),
    ).where(Trade.user_id == user_id, Trade.result.in_(FINAL))
    if account:
        q = q.where(Trade.account == account)
    if source:
        q = q.where(Trade.source == source)
    if since is not None:
        q = q.where(Trade.opened_at >= since)
    async with session_scope() as s:
        r = (await s.execute(q)).one()
    decided = int(r.wins) + int(r.losses)
    q2 = lambda v: str(Decimal(v).quantize(Decimal("0.01")))  # noqa: E731
    return {"trades": int(r.trades), "wins": int(r.wins), "losses": int(r.losses), "refunds": int(r.refunds),
            "win_rate": round(int(r.wins) / decided * 100, 1) if decided else None, "pnl": q2(r.pnl),
            "avg_stake": q2(r.avg_stake), "max_profit": q2(max(Decimal(r.best), Decimal(0))),
            "max_loss": q2(min(Decimal(r.worst), Decimal(0)))}


async def user_stats(user_id: int) -> dict:
    now = utcnow()
    day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    out = {}
    for account in ("demo", "real", "mock"):
        out[account] = {
            "total": await _block(user_id, account, "auto"),
            "day": await _block(user_id, account, "auto", day),
            "week": await _block(user_id, account, "auto", now - timedelta(days=7)),
            "month": await _block(user_id, account, "auto", now - timedelta(days=30)),
        }
    out["signals"] = {"executed": await _block(user_id, None, "signal")}
    async with session_scope() as s:
        counts = dict((await s.execute(select(Signal.status, func.count()).where(Signal.user_id == user_id)
                                       .group_by(Signal.status))).all())
    out["signals"]["by_status"] = {k: int(v) for k, v in counts.items()}
    return out


async def sessions(user_id: int, limit: int = 30) -> list[dict]:
    from .sessions import session_view
    async with session_scope() as s:
        rows = (await s.execute(select(TradeSession).where(TradeSession.user_id == user_id)
                                .order_by(TradeSession.id.desc()).limit(limit))).scalars().all()
    return [session_view(r) for r in rows]


async def trades(user_id: int, account: str | None, limit: int, offset: int) -> list[dict]:
    q = select(Trade).where(Trade.user_id == user_id)
    if account:
        q = q.where(Trade.account == account)
    async with session_scope() as s:
        rows = (await s.execute(q.order_by(Trade.id.desc()).limit(limit).offset(offset))).scalars().all()
    return [{"id": t.id, "account": t.account, "source": t.source, "symbol": t.symbol, "direction": t.direction,
             "stake": str(t.stake), "payout": t.payout, "open_price": str(t.open_price) if t.open_price else None,
             "close_price": str(t.close_price) if t.close_price else None, "result": t.result, "pnl": str(t.pnl),
             "opened_at": t.opened_at.isoformat(), "expires_at": t.expires_at.isoformat(),
             "session_id": t.session_id, "broker_ref": t.broker_ref} for t in rows]
