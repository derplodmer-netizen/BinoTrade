"""BinoTrade API (FastAPI). Run: uvicorn app.main:app --host 0.0.0.0 --port $PORT"""
from __future__ import annotations

import asyncio
import hmac
import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from .api.deps import RateLimiter, domain_errors
from .api.v1 import account, admin, broker, education, health, trading
from .container import build_container
from .core.config import get_settings
from .core.db import dispose, init_engine
from .core.logging_setup import setup_logging

log = logging.getLogger("app")


@asynccontextmanager
async def lifespan(app: FastAPI):
    s = get_settings()
    setup_logging(s.log_level)
    problems = s.production_problems()
    if problems:
        raise RuntimeError("unsafe configuration: " + "; ".join(problems))
    if s.access_requires_referral and not s.mock_mode and not s.binodex_partner_api_key:
        log.warning("ACCESS_REQUIRES_REFERRAL is on but BINODEX_PARTNER_API_KEY is empty: referral attribution relies "
                    "only on Binodex's is_partner_client flag; set the Partner API key to check accounts registered "
                    "through BINODEX_REF_LINK")
    init_engine(s.database_url)
    c = build_container(s)
    app.state.container = c
    redis = None
    if s.redis_url:
        try:
            import redis.asyncio as aioredis
            redis = aioredis.from_url(s.redis_url)
            c.redis = redis
        except Exception as exc:
            log.warning("redis unavailable (%s): in-process rate limits", type(exc).__name__)
    app.state.limiter = RateLimiter(redis)
    bots = None
    if s.bot_token:
        from .bot.setup import Bots
        from .bot.setup import setup_in_background
        bots = Bots(c)
        app.state.bot_username = None
        app.state.tg_setup = asyncio.create_task(setup_in_background(c, bots, app.state))
    app.state.bots = bots
    runner = None
    if os.getenv("RUN_WORKER_IN_API", "true").lower() in ("1", "true", "yes"):
        from .workers.runner import Runner
        runner = Runner(c, bots)
        await runner.start()
    log.info("%s API started (mode=%s, executor=%s)", s.app_name, c.mode, bool(runner))
    yield
    task = getattr(app.state, "tg_setup", None)
    if task is not None and not task.done():
        task.cancel()
    if runner:
        await runner.stop()
    if bots:
        await bots.close()
    await c.aclose()
    await dispose()


def create_app() -> FastAPI:
    s = get_settings()
    app = FastAPI(title=f"{s.app_name} API", version="1.0.0", lifespan=lifespan,
                  docs_url="/api/docs" if s.debug or os.getenv("EXPOSE_DOCS") == "true" else None,
                  openapi_url="/api/openapi.json")
    app.add_middleware(CORSMiddleware, allow_origins=s.cors_list, allow_credentials=False,
                       allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
                       allow_headers=["Authorization", "Content-Type", "Idempotency-Key"], max_age=600)
    domain_errors(app)

    from .brokers.binodex.partner_api import PartnerApiError

    @app.exception_handler(PartnerApiError)
    async def partner_error(_r: Request, exc: PartnerApiError):
        return JSONResponse({"error": {"code": exc.reason or "partner_error", "message": exc.message}},
                            status_code=502 if exc.status >= 500 or exc.status == 0 else exc.status)

    @app.exception_handler(Exception)
    async def unhandled(_r: Request, exc: Exception):
        log.exception("unhandled error")
        return JSONResponse({"error": {"code": "internal", "message": "Внутренняя ошибка сервера"}}, status_code=500)

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        resp = await call_next(request)
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        path = request.url.path
        if path.startswith("/api/") or path.startswith("/telegram/"):
            resp.headers.setdefault("Referrer-Policy", "no-referrer")
            resp.headers.setdefault("Cache-Control", "no-store")
        else:
            # Mini App pages (single-service mode). CSP per the Binodex Broker API doc + Telegram + YouTube.
            resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
            resp.headers.setdefault("Cache-Control", "public, max-age=604800, immutable" if path.startswith("/assets/")
                                    else "no-cache")
            resp.headers.setdefault("Content-Security-Policy", MINIAPP_CSP)
        return resp

    for r in (account.router, broker.router, trading.router, education.router, admin.router, health.router):
        app.include_router(r, prefix="/api/v1")

    @app.post("/telegram/webhook/{which}", include_in_schema=False)
    async def telegram_webhook(which: str, request: Request):
        settings = request.app.state.container.settings
        bots = request.app.state.bots
        got = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
        if not settings.webhook_secret or not hmac.compare_digest(got, settings.webhook_secret):
            log.warning("telegram webhook %s: wrong secret token (the webhook was set with another WEBHOOK_SECRET)", which)
            return JSONResponse({"ok": False}, status_code=403)
        if bots is None:
            # Telegram setup is still running in the background (or failed): Telegram will retry the update
            log.warning("telegram webhook %s: update received before the bots are ready", which)
            return JSONResponse({"ok": False}, status_code=503)
        from aiogram.types import Update
        bot, dp = (bots.user, bots.user_dp) if which == "user" else (bots.admin, bots.admin_dp)
        if bot is None:
            return JSONResponse({"ok": False}, status_code=404)
        update = Update.model_validate(await request.json(), context={"bot": bot})
        msg = update.message
        log.info("telegram update %s on %s bot: %s", update.update_id, which,
                 (msg.text or "")[:32] if msg is not None else update.event_type)
        try:
            await dp.feed_update(bot, update)
        except Exception:
            # A failing handler must not make Telegram re-send the same update forever and stall the queue.
            log.exception("telegram update %s failed in the %s bot handler", update.update_id, which)
        return {"ok": True}

    # Single-service mode: the built Mini App (STATIC_DIR) is served from the same domain as the API.
    static_dir = os.getenv("STATIC_DIR", "")
    if static_dir and os.path.isfile(os.path.join(static_dir, "index.html")):
        from fastapi.staticfiles import StaticFiles
        app.mount("/", StaticFiles(directory=static_dir, html=True), name="miniapp")
        log.info("serving Mini App from %s", static_dir)

    return app


MINIAPP_CSP = ("default-src 'self'; script-src 'self' https://telegram.org; style-src 'self' 'unsafe-inline'; "
               "img-src 'self' data: https:; font-src 'self' https://binodex.app https://binrus.org; "
               "connect-src 'self' https://api.binodex.app https://api.binrus.org; "
               "frame-src https://binodex.app https://binrus.org https://*.onramper.com https://www.youtube-nocookie.com; "
               "media-src 'self' https:; frame-ancestors https://web.telegram.org https://*.telegram.org 'self'; "
               "base-uri 'none'; form-action 'self'")

app = create_app()
