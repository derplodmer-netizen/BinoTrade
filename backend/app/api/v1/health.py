"""/health — liveness (process up) and readiness (database reachable). No secrets, no details."""
from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from ...core.db import ping

router = APIRouter(prefix="/health", tags=["health"])


@router.get("")
async def live(request: Request):
    c = request.app.state.container
    return {"status": "ok", "app": c.settings.app_name, "mode": c.mode}


@router.get("/ready")
async def ready():
    try:
        await ping()
    except Exception:
        return JSONResponse({"status": "unavailable", "database": False}, status_code=503)
    return {"status": "ok", "database": True}
