"""HTTP client for the BinoDex Broker API.

Only endpoints that the official broker-web actually calls are implemented, with the
same paths and bodies (commit b571ff8):

    POST /broker/user-auth/email/send-code   src/app/api/auth/send-code/route.ts
    POST /broker/user-auth/email/login       src/app/api/auth/login/route.ts
    POST /broker/user-auth/refresh           src/app/api/auth/refresh/route.ts
    GET  /broker/user                        src/app/api/user/route.ts
    GET  /broker/pairs/binary                src/app/api/pairs/binary/route.ts   (no token)
    GET  /broker/chart                       src/app/api/chart/route.ts          (no token)
    POST /broker/widget-sessions             src/app/api/widget-session/route.ts (deposit/withdraw widget)
    GET  /broker/user/trades                 src/app/api/trades/route.ts  GET
    POST /broker/user/trades                 src/app/api/trades/route.ts  POST  (REST fallback of
                                             use-broker-socket.ts openTrade: {asset_id, amount, action,
                                             duration, is_demo})

Added in BinoTrade from the official Broker API documentation (binopartner.com/ru/admin/broker-api-docs):
    POST /broker/oauth/token                 OAuth 2.0 authorization code exchange (server-to-server)
    GET  /broker/user/payments/:payment_id   {id, type, status, sum, timestamp}; 404 for unknown / foreign ids

Every trade call states its account explicitly (is_demo=True for the demo account, False for the real
one); there is no default. A response that reports the other account than the one requested raises
RealTradingBlocked (account mismatch), and the broker stops trading on that account.

Trading and market endpoints are added in later stages. The client never logs tokens,
the client secret or request bodies.
"""
from __future__ import annotations

import logging
from typing import Any

import httpx

from .errors import BinoDexApiError, BinoDexBadResponse, BinoDexNotConfigured, BinoDexUnavailable, RealTradingBlocked
from .types import BinaryPair, BrokerTrade, BrokerUser, Candle, LoginResult, TokenPair, parse_candles, parse_trades

log = logging.getLogger("binodex")

DEFAULT_API_URL = "https://api.binodex.app/v1"


class BinoDexClient:
    def __init__(self, client_id: str, client_secret: str, api_url: str = DEFAULT_API_URL,
                 timeout: float = 15.0, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.client_id = client_id
        self._secret = client_secret
        self.api_url = (api_url or DEFAULT_API_URL).rstrip("/")
        self._http = httpx.AsyncClient(base_url=self.api_url, timeout=timeout, transport=transport,
                                       headers={"Accept": "application/json"})

    @property
    def configured(self) -> bool:
        return bool(self.client_id and self._secret)

    async def aclose(self) -> None:
        await self._http.aclose()

    # ------------------------------------------------------------------ transport
    async def _request(self, method: str, path: str, *, token: str | None = None,
                       json: dict | None = None, params: dict | None = None,
                       headers: dict | None = None) -> Any:
        h: dict[str, str] = dict(headers or {})
        if token:
            h["Authorization"] = f"Bearer {token}"
        try:
            res = await self._http.request(method, path, json=json, params=params, headers=h)
        except httpx.TimeoutException as exc:
            log.warning("binodex %s %s: timeout", method, path)
            raise BinoDexUnavailable("BinoDex не ответил вовремя") from exc
        except httpx.HTTPError as exc:
            log.warning("binodex %s %s: network error %s", method, path, type(exc).__name__)
            raise BinoDexUnavailable("BinoDex недоступен") from exc

        try:
            data = res.json()
        except ValueError:
            data = None

        if res.is_success:
            if data is None:
                raise BinoDexBadResponse(f"{path}: non-JSON response")
            return data

        err = data.get("error") if isinstance(data, dict) else None
        message = (err.get("message") if isinstance(err, dict) else None) or f"Broker API {res.status_code}"
        details = err.get("details") if isinstance(err, dict) else None
        log.info("binodex %s %s -> %s %s", method, path, res.status_code, message)
        if res.status_code >= 500:
            raise BinoDexUnavailable(message)
        raise BinoDexApiError(str(message), res.status_code, details)

    def _credentials(self) -> dict:
        if not self.configured:
            raise BinoDexNotConfigured("BinoDex не настроен на сервере")
        return {"client_id": self.client_id, "client_secret": self._secret}

    # ------------------------------------------------------------------ auth
    async def send_code(self, email: str, ip: str | None = None) -> bool:
        # ip = the END USER's IP (Broker API doc): a new user's country is taken from it.
        body = {**self._credentials(), "email": email}
        if ip:
            body["ip"] = ip
        data = await self._request("POST", "/broker/user-auth/email/send-code", json=body)
        if not isinstance(data, dict) or not isinstance(data.get("status"), bool):
            raise BinoDexBadResponse("send-code: field 'status' is missing")
        return data["status"]

    async def login(self, email: str, code: str, partner_code: str | None = None, ip: str | None = None) -> LoginResult:
        # A new e-mail is registered here, attributed to the partner (Broker API doc, email-OTP auth).
        body = {**self._credentials(), "email": email, "code": code}
        if partner_code:
            body["partner_code"] = partner_code
        if ip:
            body["ip"] = ip
        return LoginResult.parse(await self._request("POST", "/broker/user-auth/email/login", json=body))

    async def refresh(self, refresh_token: str) -> TokenPair:
        # broker-web sends only the refresh token here, without client credentials.
        data = await self._request("POST", "/broker/user-auth/refresh", json={"refresh_token": refresh_token})
        return TokenPair.parse(data, "refresh")

    # ------------------------------------------------------------------ account
    async def get_user(self, access_token: str) -> BrokerUser:
        return BrokerUser.parse(await self._request("GET", "/broker/user", token=access_token))

    # ------------------------------------------------------------------ market (public)
    async def get_pairs(self) -> list[BinaryPair]:
        data = await self._request("GET", "/broker/pairs/binary")
        if not isinstance(data, list):
            raise BinoDexBadResponse("pairs/binary: expected an array")
        out: list[BinaryPair] = []
        for row in data:
            try:
                out.append(BinaryPair.parse(row))
            except BinoDexBadResponse as exc:      # one broken row must not hide the others
                log.warning("binodex pair skipped: %s", exc)
        return out

    async def get_futures_pairs(self) -> list[dict]:
        """Futures-tradable pairs (public): id, symbol (bare ticker), type, digits, tick_size, max_leverage."""
        data = await self._request("GET", "/broker/pairs/futures")
        return [r for r in data if isinstance(r, dict) and "id" in r and "symbol" in r] if isinstance(data, list) else []

    async def get_forex_pairs(self) -> list[dict]:
        """Forex instruments (public): id (same asset_id as in binary), symbol, digits, pip_size, swaps, is_open…"""
        data = await self._request("GET", "/broker/pairs/forex")
        return [r for r in data if isinstance(r, dict) and "id" in r and "symbol" in r] if isinstance(data, list) else []

    async def get_chart(self, asset_id: int, interval: str, start_time_ms: int, limit: int) -> list[Candle]:
        # start_time is required by the live API ("start_time (ms epoch) is required").
        params = {"asset_id": str(asset_id), "interval": interval, "limit": str(limit),
                  "start_time": str(int(start_time_ms))}
        return parse_candles(await self._request("GET", "/broker/chart", params=params))

    # ------------------------------------------------------------------ trades
    async def open_trade(self, access_token: str, asset_id: int, amount: float, action: str, duration: int,
                         idempotency_key: str, *, is_demo: bool) -> BrokerTrade:
        if action not in ("up", "down"):
            raise ValueError("action must be up or down")
        if not isinstance(is_demo, bool):
            raise ValueError("is_demo must be stated explicitly")
        body = {"asset_id": int(asset_id), "amount": round(float(amount), 2), "action": action,
                "duration": int(duration), "is_demo": is_demo}
        # The Idempotency-Key header is what the BinoDex pay API uses (pay-sdk core/wire.ts). Whether
        # /broker/user/trades honours it is NOT documented, so duplicates are prevented by Kairo's
        # order journal and history reconciliation, not by this header.
        data = await self._request("POST", "/broker/user/trades", token=access_token, json=body,
                                   headers={"Idempotency-Key": idempotency_key})
        trade = BrokerTrade.parse(data, "open_trade")
        if trade.is_demo is not None and trade.is_demo != is_demo:
            raise RealTradingBlocked(f"BinoDex reported trade {trade.id} on the {'real' if trade.is_demo is False else 'demo'} "
                                     f"account, {'demo' if is_demo else 'real'} was requested")
        return trade

    async def open_demo_trade(self, access_token: str, asset_id: int, amount: float, action: str,
                              duration: int, idempotency_key: str) -> BrokerTrade:
        return await self.open_trade(access_token, asset_id, amount, action, duration, idempotency_key, is_demo=True)

    async def list_trades(self, access_token: str, status: str, *, is_demo: bool, limit: int = 50,
                          offset: int = 0) -> list[BrokerTrade]:
        if status not in ("open", "closed"):
            raise ValueError("status must be open or closed")
        params = {"status": status, "is_demo": "true" if is_demo else "false", "limit": str(limit), "offset": str(offset)}
        trades = parse_trades(await self._request("GET", "/broker/user/trades", token=access_token, params=params))
        # a row from the other account is never taken for this one
        return [t for t in trades if t.is_demo is None or t.is_demo == is_demo]

    async def list_demo_trades(self, access_token: str, status: str, limit: int = 50, offset: int = 0) -> list[BrokerTrade]:
        return await self.list_trades(access_token, status, is_demo=True, limit=limit, offset=offset)

    async def payments_summary(self, access_token: str) -> dict:
        """GET /broker/user/payments/summary: lifetime deposits/withdrawals (real money, completed only).
        The Broker API doc recommends it over the balance for "has deposited" decisions."""
        data = await self._request("GET", "/broker/user/payments/summary", token=access_token)
        dep = data.get("deposits") if isinstance(data, dict) else None
        if not isinstance(dep, dict) or not isinstance(dep.get("count"), int):
            raise BinoDexBadResponse("payments/summary: field 'deposits.count' is missing")
        return data

    # ------------------------------------------------------------------ payments widget
    async def create_widget_session(self, access_token: str, mode: str, origin: str, user_ip: str | None) -> dict:
        """One-time session for the official pay widget. The body is relayed to the browser unchanged
        (pay-sdk README: Elements and the iframe read api_bases, widget_origins, geo, region from it)."""
        if mode not in ("deposit", "withdraw"):
            raise ValueError("mode must be deposit or withdraw")
        body = {"origin": origin, "mode": mode}
        if user_ip:
            body["user_ip"] = user_ip
        data = await self._request("POST", "/broker/widget-sessions", token=access_token, json=body)
        if not isinstance(data, dict) or not isinstance(data.get("session"), str) or not data["session"]:
            raise BinoDexBadResponse("widget-sessions: field 'session' is missing")
        return data

    async def demo_topup(self, access_token: str) -> dict:
        """POST /broker/user/demo/topup: refill the DEMO account to 10 000 USD (allowed while demo total <= 10,
        once per 10 minutes). Errors carry details.code: DEMO_BALANCE_LIMIT_EXCEEDED, DEMO_TOPUP_COOLDOWN,
        DEMO_TOPUP_DISABLED (404)."""
        data = await self._request("POST", "/broker/user/demo/topup", token=access_token)
        if not isinstance(data, dict) or not isinstance(data.get("demo"), dict):
            raise BinoDexBadResponse("demo/topup: field 'demo' is missing")
        return data

    # ------------------------------------------------------------------ added from the official docs
    async def oauth_token(self, code: str, redirect_uri: str) -> LoginResult:
        """POST /broker/oauth/token (grant_type=authorization_code). 401 = bad client keys (the code survives),
        400 = code invalid/expired/used or redirect_uri mismatch (the code is burnt).
        The doc shows `user` with id/email/is_partner_client only; missing fields parse as defaults."""
        body = {**self._credentials(), "grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri}
        return LoginResult.parse(await self._request("POST", "/broker/oauth/token", json=body))

    async def get_payment(self, access_token: str, payment_id: int) -> dict | None:
        """GET /broker/user/payments/:id. None when Binodex answers 404 (unknown, hidden or another user's)."""
        try:
            data = await self._request("GET", f"/broker/user/payments/{int(payment_id)}", token=access_token)
        except BinoDexApiError as exc:
            if exc.status == 404:
                return None
            raise
        if not isinstance(data, dict) or not isinstance(data.get("id"), int) or not isinstance(data.get("type"), str) \
                or not isinstance(data.get("status"), str):
            raise BinoDexBadResponse("user/payments/:id: fields id/type/status are missing")
        return data
