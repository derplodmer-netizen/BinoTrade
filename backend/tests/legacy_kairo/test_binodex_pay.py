"""Deposit / withdraw: widget session relay (POST /broker/widget-sessions) and the bundled official SDK."""
from __future__ import annotations

import pathlib

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app.config import Settings
from tests.binodex_fake import CLIENT_ID, CLIENT_SECRET, FakeBinoDex
from tests.test_api import TOKEN, make_init_data

ROOT = pathlib.Path(__file__).resolve().parent.parent


@pytest.fixture
def env(tmp_path, monkeypatch):
    fake = FakeBinoDex()
    from app.api import broker as broker_api
    from app.brokers.binodex import client as client_mod
    broker_api._hits.clear()
    transport = fake.transport()

    class C(client_mod.BinoDexClient):
        def __init__(self, *a, **kw):
            super().__init__(*a, transport=transport, **kw)
    monkeypatch.setattr(client_mod, "BinoDexClient", C)
    from app.main import create_app
    s = Settings(bot_token=TOKEN, database_url=f"sqlite+aiosqlite:///{tmp_path}/p.db", market_provider="simulated",
                 log_dir=str(tmp_path), webapp_url="https://kairo.example.com/", binodex_client_id=CLIENT_ID,
                 binodex_client_secret=CLIENT_SECRET, binodex_token_key=Fernet.generate_key().decode(),
                 binodex_poll_sec=60)
    with TestClient(create_app(s, with_bot=False)) as c:
        yield c, fake


def h(uid=1):
    return {"X-Init-Data": make_init_data(uid)}


def link(c, fake, uid=1):
    c.post("/api/broker/binodex/send-code", json={"email": "trader@example.com"}, headers=h(uid))
    assert c.post("/api/broker/binodex/link", json={"email": "trader@example.com", "code": "123456"},
                  headers=h(uid)).status_code == 200


@pytest.mark.parametrize("mode", ["deposit", "withdraw"])
def test_widget_session_is_relayed_unchanged(env, mode):
    c, fake = env
    link(c, fake)
    r = c.post("/api/broker/binodex/widget-session", json={"mode": mode}, headers=h())
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["session"].startswith("wss_") and body["widget_origins"] == ["https://binodex.app"]
    sent = fake.widget_requests[-1]
    assert sent["mode"] == mode and sent["origin"] == "https://kairo.example.com"
    assert "user_ip" not in sent                              # test client is local: never send a private IP
    for tok in list(fake.access) + list(fake.refresh):
        assert tok not in r.text


def test_widget_session_rules(env):
    c, fake = env
    assert c.post("/api/broker/binodex/widget-session", json={"mode": "deposit"}).status_code == 401
    r = c.post("/api/broker/binodex/widget-session", json={"mode": "deposit"}, headers=h(5))
    assert r.status_code == 409 and r.json()["code"] == "relink_required"
    link(c, fake)
    assert c.post("/api/broker/binodex/widget-session", json={"mode": "steal"}, headers=h()).status_code == 422
    fake.access.clear()                                       # expired token: refreshed once, then works
    assert c.post("/api/broker/binodex/widget-session", json={"mode": "deposit"}, headers=h()).status_code == 200


def test_pay_config_has_no_secret(env):
    c, fake = env
    link(c, fake)
    r = c.get("/api/broker/binodex/pay-config", headers=h())
    assert r.json() == {"client_id": CLIENT_ID, "platform_url": "https://binodex.app"}
    assert CLIENT_SECRET not in r.text


def test_vendored_sdk_is_the_official_bundle():
    js = (ROOT / "webapp/vendor/binodex-pay.js").read_text(encoding="utf-8")
    assert "@binopartner/pay-sdk" in js.splitlines()[0] and "BinodexPay" in js
    app = (ROOT / "webapp/app.js").read_text(encoding="utf-8")
    assert "/api/broker/binodex/widget-session" in app and "createSession" in app


# ---------------------------------------------------------------- Broker API doc (partner README) details
def test_end_user_ip_is_sent_on_send_code_and_login(env, monkeypatch):
    c, fake = env
    from app.api import broker as broker_api
    monkeypatch.setattr(broker_api, "_client_ip", lambda request: "203.0.113.7")
    link(c, fake)
    assert [b.get("ip") for b in fake.auth_bodies[-2:]] == ["203.0.113.7", "203.0.113.7"]


def test_demo_topup(env):
    c, fake = env
    link(c, fake)
    r = c.post("/api/broker/binodex/demo-topup", headers=h())
    assert r.status_code == 400 and r.json()["code"] == "topup_not_yet"         # demo is $10 000
    fake.demo_balance[501] = 4.5
    r = c.post("/api/broker/binodex/demo-topup", headers=h())
    assert r.status_code == 200 and r.json()["demo"]["total"] == 10000 and r.json()["credited"] == 9995.5
    fake.demo_balance[501] = 1.0
    r = c.post("/api/broker/binodex/demo-topup", headers=h())
    assert r.status_code == 429 and r.json()["code"] == "topup_cooldown" and r.json()["retry_after"] > 0


def test_blocked_account_is_reported(env):
    c, fake = env
    import httpx
    c.post("/api/broker/binodex/send-code", json={"email": "trader@example.com"}, headers=h())
    fake.fail["/broker/user-auth/email/login"] = httpx.Response(403, json={"error": {"message": "Account blocked", "details": {}}})
    r = c.post("/api/broker/binodex/link", json={"email": "trader@example.com", "code": "123456"}, headers=h())
    assert r.status_code == 403 and r.json()["code"] == "account_blocked"
