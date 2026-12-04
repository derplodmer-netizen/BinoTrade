"""Binodex Partner API client (read-only), written from the official documentation
(binopartner.com/ru/admin/api-docs, received 30.11.2026).

    base   https://api.binopartner.com/v1
    auth   Authorization: Bearer <partner API key>     (never ?token=: it would leak into logs)
    2xx    {"code": 200, "message": "...", "data": {...}}
    error  {"code": 401, "message": "...", "reason": "UNAUTHORIZED_INVALID_JWT"}
    limit  300 requests/min per IP; PnL cards 20/min per partner and 2 at once

Endpoints used by BinoTrade:
    GET /partner-api/stats/overall                 admin dashboard
    GET /partner-api/stats/today                   admin dashboard
    GET /partner-api/stats/trader/{id}             partner attribution check (404 USER_NOT_FOUND = not ours)
    GET /partner-api/ref                           referral links (base of deposit / trade links)
    GET /partner-api/trader/{id}/positions         support view of open positions (demo excluded)
    GET /partner-api/pnl-card/binary/{trade_id}    image of a closed trade, re-hosted by the bot

Chart snapshots (https://binodex.app/og/<pair>?key=...) carry the key in the URL, so they are fetched only
server-side (snapshot_url is never returned to the browser).
The client never logs the key.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote, urlencode

import httpx

log = logging.getLogger("binodex.partner")

DEFAULT_PARTNER_URL = "https://api.binopartner.com/v1"
DEFAULT_PLATFORM_URL = "https://binodex.app"
PNL_PRODUCTS = ("binary", "futures", "forex", "predictions")


class PartnerApiError(Exception):
    def __init__(self, status: int, reason: str | None, message: str) -> None:
        super().__init__(message)
        self.status, self.reason, self.message = status, reason, message

    @property
    def retryable(self) -> bool:
        return self.status in (429, 502, 503, 504) or self.reason in ("PNL_CARD_BUSY", "PNL_CARD_UNAVAILABLE",
                                                                       "PNL_CARD_TIMEOUT", "PNL_CARD_RENDER_FAILED")


class PartnerNotConfigured(PartnerApiError):
    def __init__(self) -> None:
        super().__init__(0, "NOT_CONFIGURED", "BINODEX_PARTNER_API_KEY is not set")


@dataclass(frozen=True)
class RefLink:
    type: str
    region: str
    name: str | None
    url: str


def trade_link(base_url: str, *, symbol: str, is_otc: bool, expiry_sec: int | None = None,
               amount: float | None = None, account: str | None = "demo") -> str:
    """Partner API doc, "Trade link": ?pair=EUR_USD-OTC&expiry=60&amount=50&account=demo.
    Opens the platform with the trade prepared; the user still confirms it there."""
    if account not in ("demo", "real", None):
        raise ValueError("account must be demo, real or None")
    base_symbol = symbol.strip()
    for suffix in (" OTC", "-OTC", "_OTC"):
        if base_symbol.upper().endswith(suffix):
            base_symbol = base_symbol[: -len(suffix)]
    pair = base_symbol.replace("/", "_") + ("-OTC" if is_otc else "")
    params: dict[str, Any] = {"pair": pair}
    if account is not None:          # without it the platform keeps the trader's own account choice
        params["account"] = account
    if expiry_sec is not None:
        params["expiry"] = max(30, min(3600, int(expiry_sec)))     # the platform clamps to 30 s .. 1 h
    if amount is not None and amount > 0:
        params["amount"] = f"{amount:g}"
    sep = "&" if "?" in base_url else "?"
    return f"{base_url}{sep}{urlencode(params)}"


def deposit_link(base_url: str, method: str = "crypto") -> str:
    method = method if method in ("crypto", "card") else "crypto"
    sep = "&" if "?" in base_url else "?"
    return f"{base_url}{sep}deposit={method}"


def snapshot_pair(symbol: str, is_otc: bool) -> str:
    """'EUR/USD' + OTC -> 'eurusd-otc' (Chart snapshots: no slash, case-insensitive)."""
    return "".join(ch for ch in symbol.lower() if ch.isalnum()) + ("-otc" if is_otc else "")


class PartnerApiClient:
    def __init__(self, api_key: str, base_url: str = DEFAULT_PARTNER_URL, platform_url: str = DEFAULT_PLATFORM_URL,
                 timeout: float = 15.0, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._key = api_key
        self.base_url = (base_url or DEFAULT_PARTNER_URL).rstrip("/")
        self.platform_url = (platform_url or DEFAULT_PLATFORM_URL).rstrip("/")
        self._http = httpx.AsyncClient(timeout=timeout, transport=transport)

    @property
    def configured(self) -> bool:
        return bool(self._key)

    async def aclose(self) -> None:
        await self._http.aclose()

    def _headers(self) -> dict:
        if not self._key:
            raise PartnerNotConfigured()
        return {"Authorization": f"Bearer {self._key}", "Accept": "application/json"}

    @staticmethod
    def _error(res: httpx.Response) -> PartnerApiError:
        try:
            body = res.json()
        except ValueError:
            body = {}
        reason = body.get("reason") if isinstance(body, dict) else None
        message = (body.get("message") if isinstance(body, dict) else None) or f"Partner API {res.status_code}"
        log.info("partner api %s -> %s %s", res.request.url.path, res.status_code, reason)
        return PartnerApiError(res.status_code, reason, str(message))

    async def _get(self, path: str, params: dict | None = None) -> Any:
        try:
            res = await self._http.get(f"{self.base_url}{path}", params=params, headers=self._headers())
        except httpx.HTTPError as exc:
            raise PartnerApiError(503, "NETWORK", f"Partner API unreachable ({type(exc).__name__})") from exc
        if not res.is_success:
            raise self._error(res)
        try:
            body = res.json()
        except ValueError as exc:
            raise PartnerApiError(502, "BAD_RESPONSE", "Partner API: non-JSON response") from exc
        if not isinstance(body, dict) or "data" not in body:
            raise PartnerApiError(502, "BAD_RESPONSE", "Partner API: no data envelope")
        return body["data"]

    # ------------------------------------------------------------------ stats
    async def stats_overall(self) -> dict:
        return await self._get("/partner-api/stats/overall")

    async def stats_today(self) -> dict:
        return await self._get("/partner-api/stats/today")

    async def trader(self, trader_id: int) -> dict | None:
        """None when the trader is not attributed to this partner (404 USER_NOT_FOUND)."""
        try:
            return await self._get(f"/partner-api/stats/trader/{int(trader_id)}")
        except PartnerApiError as exc:
            if exc.status == 404:
                return None
            raise

    async def positions(self, trader_id: int) -> dict | None:
        try:
            return await self._get(f"/partner-api/trader/{int(trader_id)}/positions")
        except PartnerApiError as exc:
            if exc.status == 404:
                return None
            raise

    async def ref_links(self) -> list[RefLink]:
        data = await self._get("/partner-api/ref")
        if not isinstance(data, list):
            raise PartnerApiError(502, "BAD_RESPONSE", "ref: expected an array")
        return [RefLink(type=str(r.get("type") or ""), region=str(r.get("region") or ""), name=r.get("name"),
                        url=str(r["url"])) for r in data if isinstance(r, dict) and isinstance(r.get("url"), str)]

    async def ref_link(self, region: str = "global") -> str | None:
        links = [r for r in await self.ref_links() if r.type == "partner"]
        for r in links:
            if r.region == region:
                return r.url
        return links[0].url if links else None

    # ------------------------------------------------------------------ images
    async def pnl_card(self, product: str, trade_id: int, *, lang: str = "ru", fmt: str = "png") -> tuple[bytes, str]:
        """(image bytes, content type). Raises PartnerApiError (403 API_MONEY_DISABLED, 404 TRADE_NOT_FOUND,
        409 TRADE_NOT_CLOSED, 429 ...)."""
        if product not in PNL_PRODUCTS:
            raise ValueError("unknown product")
        params = {"lang": lang, "format": fmt if fmt in ("png", "webp") else "png"}
        try:
            res = await self._http.get(f"{self.base_url}/partner-api/pnl-card/{product}/{int(trade_id)}",
                                       params=params, headers=self._headers(), timeout=40.0)
        except httpx.HTTPError as exc:
            raise PartnerApiError(503, "NETWORK", "Partner API unreachable") from exc
        if not res.is_success:
            raise self._error(res)
        ctype = res.headers.get("content-type", "")
        if not ctype.startswith("image/"):
            raise PartnerApiError(502, "BAD_RESPONSE", "pnl-card: not an image")
        return res.content, ctype

    def _snapshot_url(self, symbol: str, is_otc: bool, *, tf: str = "1m", expiry_sec: int | None = None,
                      lang: str = "ru", market: str = "binary") -> str:
        pair = snapshot_pair(symbol, is_otc)
        prefix = {"binary": "", "forex": "forex/", "futures": "futures/"}[market]
        params = {"key": self._key, "tf": tf, "indicators": "rsi:14", "lang": lang, "theme": "dark",
                  "width": 1200, "height": 675, "dpr": 1}
        if market == "binary" and expiry_sec:
            params["expiry"] = int(expiry_sec)
        return f"{self.platform_url}/og/{prefix}{quote(pair)}?{urlencode(params)}"

    async def chart_snapshot(self, symbol: str, is_otc: bool, **kw) -> bytes | None:
        """PNG of the trading-room chart for a Telegram message. None on any failure (a signal without a picture
        is still a signal). The URL holds the key and is never logged or returned."""
        if not self._key:
            return None
        try:
            res = await self._http.get(self._snapshot_url(symbol, is_otc, **kw), timeout=35.0)
        except httpx.HTTPError:
            log.info("chart snapshot for %s: network error", symbol)
            return None
        if res.is_success and res.headers.get("content-type", "").startswith("image/"):
            return res.content
        log.info("chart snapshot for %s: %s", symbol, res.status_code)
        return None
