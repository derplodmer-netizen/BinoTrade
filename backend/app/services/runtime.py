"""Runtime settings (env ceilings + admin overrides) and the admin audit log."""
from __future__ import annotations

import time
from typing import Any

from sqlalchemy import select

from ..core.db import session_scope
from ..core.runtime_rules import EDITABLE, Effective, merge, validate_override
from ..models import AdminAuditLog, SystemSetting


async def write_audit(actor_id: int, actor_role: str, action: str, *, target_type: str | None = None,
                      target_id: Any = None, before: dict | None = None, after: dict | None = None,
                      reason: str | None = None, via: str = "web") -> None:
    async with session_scope() as s:
        s.add(AdminAuditLog(actor_id=actor_id, actor_role=actor_role, action=action, target_type=target_type,
                            target_id=str(target_id) if target_id is not None else None, before=before, after=after,
                            reason=(reason or None) and reason[:1000], via=via))


class RuntimeSettings:
    """Cached for a few seconds; every process reads the same table, so admin changes reach the worker fast."""

    def __init__(self, env, ttl: float = 3.0) -> None:
        self.env = env
        self.ttl = ttl
        self._cached: tuple[float, Effective, dict] | None = None

    async def overrides(self) -> dict:
        async with session_scope() as s:
            rows = (await s.execute(select(SystemSetting))).scalars().all()
        return {r.key: (r.value or {}).get("v") for r in rows if r.key in EDITABLE}

    async def effective(self) -> Effective:
        now = time.monotonic()
        if self._cached and now - self._cached[0] < self.ttl:
            return self._cached[1]
        o = await self.overrides()
        eff = merge(self.env, o)
        self._cached = (now, eff, o)
        return eff

    def invalidate(self) -> None:
        self._cached = None

    async def set(self, key: str, value, *, actor_id: int, actor_role: str, reason: str | None,
                  via: str = "web") -> Any:
        stored = validate_override(key, value)
        async with session_scope() as s:
            row = await s.get(SystemSetting, key, with_for_update=True)
            before = (row.value or {}).get("v") if row else None
            if row is None:
                s.add(SystemSetting(key=key, value={"v": stored}, updated_by=actor_id))
            else:
                row.value, row.updated_by = {"v": stored}, actor_id
        await write_audit(actor_id, actor_role, "setting.update", target_type="setting", target_id=key,
                          before={"v": before}, after={"v": stored}, reason=reason, via=via)
        self.invalidate()
        return stored

    async def reset(self, key: str, *, actor_id: int, actor_role: str, reason: str | None) -> None:
        async with session_scope() as s:
            row = await s.get(SystemSetting, key)
            before = (row.value or {}).get("v") if row else None
            if row is not None:
                await s.delete(row)
        await write_audit(actor_id, actor_role, "setting.reset", target_type="setting", target_id=key,
                          before={"v": before}, after=None, reason=reason)
        self.invalidate()
