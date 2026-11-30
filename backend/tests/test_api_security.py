"""API security checks. Need FastAPI + SQLAlchemy + aiogram + httpx installed (skipped otherwise);
no database is touched: every protected route must refuse BEFORE any data access."""
from __future__ import annotations

import os

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("sqlalchemy")
pytest.importorskip("aiogram")
pytest.importorskip("httpx")

os.environ.setdefault("JWT_SECRET", "t" * 40)
os.environ.setdefault("BOT_TOKEN", "123:TEST")

from fastapi.testclient import TestClient  # noqa: E402

from app.api.deps import RateLimiter  # noqa: E402
from app.core.config import Settings  # noqa: E402
from app.main import create_app  # noqa: E402

PUBLIC = {"/api/v1/auth/telegram", "/api/v1/auth/dev", "/api/v1/health", "/api/v1/health/ready",
          "/api/v1/broker/binodex/oauth/callback", "/telegram/webhook/{which}"}


class FakeContainer:
    def __init__(self):
        self.settings = Settings(jwt_secret="t" * 40, bot_token="123:TEST", webhook_secret="hook")


@pytest.fixture()
def client():
    app = create_app()
    app.state.container = FakeContainer()
    app.state.limiter = RateLimiter()
    app.state.bots = None
    return app, TestClient(app, raise_server_exceptions=False)


def _routes(app):
    for r in app.routes:
        path = getattr(r, "path", "")
        for m in getattr(r, "methods", set()) - {"HEAD", "OPTIONS"}:
            if path.startswith("/api/v1") or path.startswith("/telegram"):
                yield m, path


def test_every_private_route_requires_auth(client):
    app, c = client
    checked = 0
    for method, path in _routes(app):
        if path in PUBLIC:
            continue
        url = path
        for part in ("{user_id}", "{session_id}", "{order_id}", "{course_id}", "{lesson_id}", "{obj_id}"):
            url = url.replace(part, "1")
        url = url.replace("{signal_id}", "x").replace("{key}", "max_stake").replace("{kind}", "lessons")
        res = c.request(method, url, json={})
        assert res.status_code in (401, 422), f"{method} {path} -> {res.status_code}"
        checked += 1
    assert checked > 40


def test_forged_bearer_token_rejected(client):
    _, c = client
    import jwt
    forged = jwt.encode({"sub": "1", "iat": 1, "exp": 9_999_999_999, "typ": "bt"}, "wrong" * 10, algorithm="HS256")
    assert c.get("/api/v1/users/me", headers={"Authorization": f"Bearer {forged}"}).status_code == 401


def test_telegram_webhook_needs_secret(client):
    _, c = client
    assert c.post("/telegram/webhook/user", json={}).status_code == 403
    assert c.post("/telegram/webhook/user", json={}, headers={"X-Telegram-Bot-Api-Secret-Token": "nope"}).status_code == 403


def test_bad_init_data_rejected(client):
    _, c = client
    res = c.post("/api/v1/auth/telegram", json={"init_data": "user=%7B%22id%22%3A1%7D&auth_date=1&hash=00"})
    assert res.status_code == 401
