"""Stage 1: BinoDexClient, token encryption, account linking and the linking API."""
from __future__ import annotations

import asyncio
import json
import subprocess
from datetime import timedelta

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.brokers.binodex.client import BinoDexClient
from app.brokers.binodex.crypto import TokenCipher
from app.brokers.binodex.errors import (BinoDexApiError, BinoDexBadResponse, BinoDexNotConfigured,
                                        BinoDexRelinkRequired, BinoDexUnavailable)
from app.brokers.binodex.types import Restrictions
from app.config import Settings
from app.db import close_db, init_db, session_scope
from app.main import create_app, make_binodex_accounts
from app.models import BrokerAccount, User
from app.services.broker_accounts import AccountError, BrokerAccountService, mask_email
from tests.binodex_fake import CLIENT_ID, CLIENT_SECRET, FakeBinoDex
from tests.test_api import TOKEN, make_init_data

API = "https://api.binodex.test/v1"


@pytest.fixture
def fake():
    return FakeBinoDex()


@pytest.fixture
def bclient(fake):
    return BinoDexClient(CLIENT_ID, CLIENT_SECRET, API, transport=fake.transport())


# ====================================================================== client
async def test_send_code_and_login_use_broker_web_bodies(fake, bclient):
    assert await bclient.send_code("trader@example.com") is True
    _, path, body, _ = fake.calls[-1]
    assert path == "/broker/user-auth/email/send-code"
    assert body == {"client_id": CLIENT_ID, "client_secret": CLIENT_SECRET, "email": "trader@example.com"}

    res = await bclient.login("trader@example.com", "123456")
    _, path, body, _ = fake.calls[-1]
    assert path == "/broker/user-auth/email/login" and "partner_code" not in body
    assert res.user.id == 501 and res.user.restrictions.can_trade is True
    assert res.user.restrictions.assets_disabled == ("XAU/USD",)
    assert res.tokens.expires_in == 3600


async def test_partner_code_is_sent_only_when_set(fake, bclient):
    await bclient.send_code("trader@example.com")
    await bclient.login("trader@example.com", "123456", partner_code="P1")
    assert fake.calls[-1][2]["partner_code"] == "P1"


async def test_get_user_sends_bearer_and_parses_balances(fake, bclient):
    await bclient.send_code("trader@example.com")
    res = await bclient.login("trader@example.com", "123456")
    user = await bclient.get_user(res.tokens.access_token)
    method, path, body, headers = fake.calls[-1]
    assert (method, path, body) == ("GET", "/broker/user", None)
    assert headers["authorization"] == f"Bearer {res.tokens.access_token}"
    assert user.demo.available == 10000.0 and user.min_trade_amount == 1.0


async def test_api_error_body_is_mapped(fake, bclient):
    with pytest.raises(BinoDexApiError) as e:
        await bclient.login("trader@example.com", "000000")
    assert e.value.status == 400 and e.value.message == "Invalid code" and e.value.details == {"field": "code"}


@pytest.mark.parametrize("forced,exc", [
    (httpx.Response(502, text="bad gateway"), BinoDexUnavailable),
    (httpx.ConnectError("down"), BinoDexUnavailable),
    (httpx.ReadTimeout("slow"), BinoDexUnavailable),
    (httpx.Response(200, text="<html>"), BinoDexBadResponse),
    (httpx.Response(200, json={"status": "yes"}), BinoDexBadResponse),
    (httpx.Response(429, json={"error": {"message": "Too many requests"}}), BinoDexApiError),
])
async def test_transport_and_format_failures(fake, bclient, forced, exc):
    fake.fail["/broker/user-auth/email/send-code"] = forced
    with pytest.raises(exc):
        await bclient.send_code("trader@example.com")


async def test_login_without_user_or_tokens_is_bad_response(fake, bclient):
    fake.fail["/broker/user-auth/email/login"] = httpx.Response(200, json={"access_token": "a", "refresh_token": "r"})
    with pytest.raises(BinoDexBadResponse):
        await bclient.login("trader@example.com", "123456")
    fake.fail["/broker/user-auth/email/login"] = httpx.Response(200, json={"user": {"id": 1}})
    with pytest.raises(BinoDexBadResponse):
        await bclient.login("trader@example.com", "123456")


async def test_not_configured_client_never_calls_api(fake):
    c = BinoDexClient(CLIENT_ID, "", API, transport=fake.transport())
    with pytest.raises(BinoDexNotConfigured):
        await c.send_code("trader@example.com")
    assert fake.calls == []


def test_unknown_restrictions_are_not_permissive():
    r = Restrictions.parse(None)
    assert r.can_trade is False and r.otc_disabled and r.market_disabled
    assert Restrictions.parse({"can_trade": "true"}).can_trade is False


# ====================================================================== crypto
def test_cipher_roundtrip_rotation_and_wrong_key():
    k1, k2 = Fernet.generate_key().decode(), Fernet.generate_key().decode()
    old = TokenCipher(k1)
    blob = old.encrypt("secret-token")
    assert "secret-token" not in blob and old.decrypt(blob) == "secret-token"
    rotated = TokenCipher(f"{k2},{k1}")
    assert rotated.decrypt(blob) == "secret-token"                      # old key still decrypts
    assert TokenCipher(k2).decrypt(rotated.rotate(blob)) == "secret-token"
    with pytest.raises(BinoDexRelinkRequired):
        TokenCipher(k2).decrypt(blob)
    with pytest.raises(BinoDexNotConfigured):
        TokenCipher("")
    with pytest.raises(BinoDexNotConfigured):
        TokenCipher("not-a-key")


# ====================================================================== service
@pytest.fixture
async def db(tmp_path):
    await init_db(f"sqlite+aiosqlite:///{tmp_path}/b.db", "simulated")
    async with session_scope() as s:
        s.add_all([User(id=1), User(id=2)])
    yield
    await close_db()


@pytest.fixture
def svc(bclient):
    return BrokerAccountService(bclient, TokenCipher(Fernet.generate_key().decode()))


async def _link(svc, fake, user_id=1, email="trader@example.com"):
    await svc.send_code(email)
    return await svc.link(user_id, email, fake.codes[email])


async def test_link_stores_only_encrypted_tokens(db, svc, fake):
    acc = await _link(svc, fake)
    assert acc.linked and acc.external_user_id == 501 and acc.email_masked == "tr***@example.com"
    assert acc.restrictions["can_trade"] is True
    assert not any("token" in k for k in acc.to_dict())
    async with session_scope() as s:
        raw = (await s.execute(text("select access_token_enc, refresh_token_enc from broker_accounts"))).one()
    live = set(fake.access) | set(fake.refresh)
    assert raw[0] not in live and raw[1] not in live
    assert not any(tok in raw[0] + raw[1] for tok in live)
    assert fake.count("/broker/user") == 1           # token was verified before saving


async def test_link_rejects_wrong_code_and_bad_input(db, svc, fake):
    await svc.send_code("trader@example.com")
    with pytest.raises(AccountError) as e:
        await svc.link(1, "trader@example.com", "999999")
    assert e.value.code == "code_invalid"
    with pytest.raises(AccountError):
        await svc.link(1, "not-an-email", "123456")
    with pytest.raises(AccountError):
        await svc.link(1, "trader@example.com", "12 34")
    assert (await svc.status(1)).linked is False


async def test_same_binodex_account_cannot_be_linked_twice(db, svc, fake):
    await _link(svc, fake, 1)
    with pytest.raises(AccountError) as e:
        await _link(svc, fake, 2)
    assert e.value.status == 409
    assert (await svc.status(2)).linked is False


async def test_user_id_mismatch_is_rejected(db, svc, fake):
    fake.fail["/broker/user"] = httpx.Response(200, json={"id": 999, "min_trade_amount": 1,
                                                           "real": {"available": 0, "held": 0, "total": 0},
                                                           "demo": {"available": 0, "held": 0, "total": 0}})
    with pytest.raises(BinoDexBadResponse):
        await _link(svc, fake)
    assert (await svc.status(1)).linked is False


async def test_access_token_cached_then_refreshed_and_rotated(db, svc, fake):
    await _link(svc, fake)
    first = await svc.access_token(1)
    assert first in fake.access and fake.count("/broker/user-auth/refresh") == 0
    async with session_scope() as s:
        acc = await s.get(BrokerAccount, (1, "binodex"))
        acc.access_expires_at = acc.access_expires_at - timedelta(hours=2)
    second = await svc.access_token(1)
    assert second != first and fake.count("/broker/user-auth/refresh") == 1
    assert await svc.access_token(1) == second                              # new token is cached
    # The rotated refresh token is the one stored: a forced refresh must succeed.
    third = await svc.access_token(1, force_refresh=True)
    assert third not in (first, second)


async def test_concurrent_callers_share_one_refresh(db, svc, fake):
    await _link(svc, fake)
    async with session_scope() as s:
        acc = await s.get(BrokerAccount, (1, "binodex"))
        acc.access_expires_at = acc.access_expires_at - timedelta(hours=2)
    tokens = await asyncio.gather(*(svc.access_token(1) for _ in range(5)))
    assert len(set(tokens)) == 1 and fake.count("/broker/user-auth/refresh") == 1


async def test_dead_refresh_token_requires_relink(db, svc, fake):
    await _link(svc, fake)
    fake.refresh.clear()                                                     # revoked on BinoDex side
    with pytest.raises(BinoDexRelinkRequired):
        await svc.access_token(1, force_refresh=True)
    assert (await svc.status(1)).status == "relink_required"
    with pytest.raises(BinoDexRelinkRequired):
        await svc.access_token(1)
    assert fake.count("/broker/user-auth/refresh") == 1                      # no hammering


async def test_network_error_on_refresh_keeps_account(db, svc, fake):
    await _link(svc, fake)
    fake.fail["/broker/user-auth/refresh"] = httpx.ConnectError("down")
    with pytest.raises(BinoDexUnavailable):
        await svc.access_token(1, force_refresh=True)
    assert (await svc.status(1)).status == "active"
    del fake.fail["/broker/user-auth/refresh"]
    assert await svc.access_token(1, force_refresh=True) in fake.access


async def test_lost_encryption_key_requires_relink(db, svc, fake, bclient):
    await _link(svc, fake)
    other = BrokerAccountService(bclient, TokenCipher(Fernet.generate_key().decode()))
    with pytest.raises(BinoDexRelinkRequired):
        await other.access_token(1)
    assert (await svc.status(1)).status == "relink_required"


async def test_relink_after_relink_required_reactivates(db, svc, fake):
    await _link(svc, fake)
    fake.refresh.clear()
    with pytest.raises(BinoDexRelinkRequired):
        await svc.access_token(1, force_refresh=True)
    acc = await _link(svc, fake)
    assert acc.status == "active" and await svc.access_token(1) in fake.access


async def test_unlink(db, svc, fake):
    await _link(svc, fake)
    await svc.unlink(1)
    assert (await svc.status(1)).linked is False
    with pytest.raises(BinoDexRelinkRequired):
        await svc.access_token(1)


def test_mask_email():
    assert mask_email("ab@x.io") == "a***@x.io" and mask_email("alexander@x.io") == "al***@x.io"


# ====================================================================== startup
def test_startup_rules(tmp_path):
    base = dict(bot_token=TOKEN, database_url=f"sqlite+aiosqlite:///{tmp_path}/s.db", market_provider="simulated",
                log_dir=str(tmp_path))
    assert make_binodex_accounts(Settings(**base)) is None                   # not configured: Kairo as before
    with pytest.raises(BinoDexNotConfigured):
        make_binodex_accounts(Settings(**base, binodex_client_id="c", binodex_client_secret="s"))
    with pytest.raises(RuntimeError):
        make_binodex_accounts(Settings(**base, binodex_client_id="c", binodex_client_secret="s",
                                       binodex_token_key=Fernet.generate_key().decode(), binodex_mode="real"))


# ====================================================================== HTTP API
@pytest.fixture
def api(tmp_path, fake):
    settings = Settings(bot_token=TOKEN, database_url=f"sqlite+aiosqlite:///{tmp_path}/api.db",
                        market_provider="simulated", trade_expiry_sec=1, log_dir=str(tmp_path))
    app = create_app(settings, with_bot=False)
    with TestClient(app) as c:
        app.state.binodex_accounts = BrokerAccountService(
            BinoDexClient(CLIENT_ID, CLIENT_SECRET, API, transport=fake.transport()),
            TokenCipher(Fernet.generate_key().decode()))
        yield c, app


def _h(uid=42):
    return {"X-Init-Data": make_init_data(uid)}


def test_api_link_flow_never_returns_tokens(api, fake):
    c, _ = api
    assert c.get("/api/broker/binodex/status", headers=_h()).json() == {"available": True, "account": {"linked": False}}
    assert c.post("/api/broker/binodex/send-code", json={"email": "Trader@Example.com "}, headers=_h()).json() == {"ok": True}
    r = c.post("/api/broker/binodex/link", json={"email": "trader@example.com", "code": "123456"}, headers=_h())
    assert r.status_code == 200, r.text
    for tok in list(fake.access) + list(fake.refresh):
        assert tok not in r.text
    assert r.json()["account"]["external_user_id"] == 501
    s = c.get("/api/broker/binodex/status", headers=_h())
    assert s.json()["account"]["linked"] is True and "token" not in s.text
    assert c.post("/api/broker/binodex/unlink", headers=_h()).json()["account"] == {"linked": False}


def test_api_errors(api, fake):
    c, _ = api
    assert c.post("/api/broker/binodex/send-code", json={"email": "x@y.zz"}).status_code == 401  # no initData
    c.post("/api/broker/binodex/send-code", json={"email": "trader@example.com"}, headers=_h())
    r = c.post("/api/broker/binodex/link", json={"email": "trader@example.com", "code": "000000"}, headers=_h())
    assert r.status_code == 400 and r.json()["code"] == "code_invalid"
    fake.fail["/broker/user-auth/email/send-code"] = httpx.ConnectError("down")
    r = c.post("/api/broker/binodex/send-code", json={"email": "trader@example.com"}, headers=_h(43))
    assert r.status_code == 503 and r.json()["code"] == "unavailable"


def test_api_rate_limit(api):
    c, _ = api
    codes = [c.post("/api/broker/binodex/send-code", json={"email": "trader@example.com"}, headers=_h(77)).status_code
             for _ in range(6)]
    assert codes[:5] == [200] * 5 and codes[5] == 429


def test_api_without_binodex_config(tmp_path):
    settings = Settings(bot_token=TOKEN, database_url=f"sqlite+aiosqlite:///{tmp_path}/n.db",
                        market_provider="simulated", log_dir=str(tmp_path))
    with TestClient(create_app(settings, with_bot=False)) as c:
        assert c.get("/api/broker/binodex/status", headers=_h()).json()["available"] is False
        assert c.post("/api/broker/binodex/send-code", json={"email": "a@b.cc"}, headers=_h()).status_code == 503


# ====================================================================== invariants
def test_demo_broker_and_engine_untouched():
    """Compared with the code as received (git tag 'baseline'); skipped outside that checkout.

    DemoBroker, the broker interface, strategies and signals are unchanged. The engine only gained
    hooks for external brokers: exactly these original lines were replaced, nothing else was removed,
    so the DemoBroker code path is the original one."""
    if subprocess.run(["git", "rev-parse", "-q", "--verify", "refs/tags/baseline"], capture_output=True).returncode:
        pytest.skip("no baseline tag")
    out = subprocess.run(["git", "diff", "--stat", "baseline", "--", "app/brokers/demo.py", "app/brokers/base.py",
                          "app/services/rules.py", "app/services/signals.py"],
                         capture_output=True, text=True, check=True)
    assert out.stdout.strip() == ""
    diff = subprocess.run(["git", "diff", "-U0", "baseline", "--", "app/services/engine.py"],
                          capture_output=True, text=True, check=True).stdout
    removed = [ln[1:].strip() for ln in diff.splitlines() if ln.startswith("-") and not ln.startswith("---")]
    assert removed == [
        "from ..brokers.base import Broker, BrokerError",
        "def __init__(self, hub: MarketHub, broker: Broker, settings: Settings) -> None:",
        "async def _pick(self, prefer: str | None = None, exclude: set[str] | None = None) -> Pick | None:",
        "async def prepare(self, user_id: int, amount: float, strategy: str, knees: int, multiplier: float) -> TradeSession:",
        'pending = (await s.execute(select(Trade).where(Trade.result == "pending"))).scalars().all()',
    ]


def test_live_check_report_has_no_secrets():
    from app.brokers.binodex.types import BrokerTrade
    from tools.binodex_live_check import trade_info
    t = BrokerTrade.parse({"id": 1, "asset_id": 2, "action": "up", "amount": 1, "payout": 90, "open_price": 1.0,
                           "access_token": "acc-SECRET", "email": "me@x.io"})
    out = json.dumps(trade_info(t))
    assert "acc-SECRET" not in out and "me@x.io" not in out


async def test_live_error_formats_are_handled(fake, bclient, db, svc):
    """Error bodies captured from the live API on 2026-11-03."""
    import pathlib
    live = json.loads((pathlib.Path(__file__).parent / "fixtures" / "binodex_live_2026-11-03.json").read_text())
    e = live["errors"]["user_bad_token"]
    fake.fail["/broker/user"] = httpx.Response(e["status"], json=e["body"])
    with pytest.raises(BinoDexApiError) as err:
        await bclient.get_user("x")
    assert err.value.is_auth and err.value.message == "Authentication failed: Invalid token"
    # Live refresh with a dead token answers 401 "Invalid token": must become relink_required.
    del fake.fail["/broker/user"]
    await _link(svc, fake)
    r = live["errors"]["refresh_bad_token"]
    fake.fail["/broker/user-auth/refresh"] = httpx.Response(r["status"], json=r["body"])
    with pytest.raises(BinoDexRelinkRequired):
        await svc.access_token(1, force_refresh=True)
    assert (await svc.status(1)).status == "relink_required"



@pytest.mark.parametrize("status,body,code", [
    (400, {"message": "Invalid code", "details": {"field": "code"}}, "code_invalid"),
    (400, {"message": "Wrong verification code", "details": {}}, "code_invalid"),
    (400, {"message": "Code expired", "details": {"field": "code"}}, "code_expired"),
    (400, {"message": "Срок действия кода истёк", "details": {}}, "code_expired"),
    (429, {"message": "Too many requests", "details": {}}, "rate_limited"),
    (400, {"message": "Account blocked", "details": {}}, "binodex_rejected"),
])
async def test_login_errors_are_classified(db, svc, fake, status, body, code):
    await svc.send_code("trader@example.com")
    fake.fail["/broker/user-auth/email/login"] = httpx.Response(status, json={"error": body})
    with pytest.raises(AccountError) as e:
        await svc.link(1, "trader@example.com", "123456")
    assert e.value.code == code
    if code == "binodex_rejected":
        assert e.value.message == "Account blocked"          # unknown wording is shown as BinoDex sent it


def test_api_rate_limit_has_code(api):
    c, _ = api
    for _ in range(5):
        c.post("/api/broker/binodex/send-code", json={"email": "trader@example.com"}, headers=_h(78))
    r = c.post("/api/broker/binodex/send-code", json={"email": "trader@example.com"}, headers=_h(78))
    assert r.status_code == 429 and r.json()["code"] == "rate_limited"
