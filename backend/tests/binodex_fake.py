"""In-process fake of the BinoDex Broker API for tests.

Request paths, bodies and response shapes follow the official broker-web (commit b571ff8):
src/app/api/auth/*, src/app/api/user/route.ts and src/lib/types.ts.
"""
from __future__ import annotations

import itertools
import json
import math
import time

import httpx

CLIENT_ID = "test-client"
CLIENT_SECRET = "mock-placeholder-not-a-secret"


def auth_user(uid: int = 501, email: str = "trader@example.com", can_trade: bool = True) -> dict:
    return {"id": uid, "email": email, "country": "UA", "nickname": "trader", "is_verified": True,
            "is_partner_client": True, "level": {"code": "basic", "rank": 1},
            "restrictions": {"is_islamic_account": False, "can_trade": can_trade,
                             "assets_disabled": {"otc": False, "market": False, "list": ["XAU/USD"]}}}


def broker_user(uid: int = 501) -> dict:
    return {"id": uid, "level": {"code": "basic", "rank": 1}, "min_trade_amount": 1,
            "real": {"available": 0, "held": 0, "total": 0},
            "demo": {"available": 10000, "held": 0, "total": 10000}}


class FakeBinoDex:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict | None, dict]] = []
        self.codes: dict[str, str] = {}          # email -> valid code
        self.users: dict[str, int] = {"trader@example.com": 501, "other@example.com": 777}
        self.access: dict[str, int] = {}         # live access token -> user id
        self.refresh: dict[str, int] = {}        # live refresh token -> user id
        self.seq = itertools.count(1)
        self.expires_in = 3600
        self.fail: dict[str, httpx.Response | Exception] = {}  # path -> forced response/exception
        self.can_trade = True
        self.pairs: list[dict] = default_pairs()
        self.clock = time.time                  # seconds; tests replace it
        self.balances = broker_user(501)
        # ---- trades (contract of broker-web POST/GET /broker/user/trades)
        self.trades: dict[int, dict] = {}
        self.trade_seq = itertools.count(9001)
        self.outcomes: dict[int, list[str]] = {}     # user id -> scripted results (win|loss|refund)
        self.demo_balance: dict[int, float] = {}     # user id -> demo available
        self.min_trade_amount = 1.0
        self.ts_ms = False                           # trade timestamps in ms instead of seconds
        self.report_real = False                     # answer as if the trade were REAL (must be blocked)
        self.report_flip = False                     # answer with the other account than requested
        self.real_balance: dict[int, float] = {}     # user id -> real available (default 0)
        self.lose_response: list[str] = []           # "after_create" | "before_create" per next POST
        self.trade_history_fail: Exception | httpx.Response | None = None
        self.reject_next: list[tuple[int, str]] = [] # (status, message) for next POSTs
        self.source = "api"
        self.widget_requests: list[dict] = []
        self.deposits: dict[int, int] = {}            # user id -> completed deposits (payments/summary)
        self.trading_enabled = True                   # Broker API trading grant
        self.auth_bodies: list[dict] = []
        self.topup_cooldown_until = 0.0

    def price(self, asset_id: int, t_ms: int) -> float:
        return round(1.14 + 0.002 * math.sin(t_ms / 60_000 + asset_id % 7), 5)

    def chart(self, params) -> httpx.Response:
        if "start_time" not in params:
            # Exact live answer (2026-11-03).
            return self._err(400, 'Validation failed: "start_time" (ms epoch) is required')
        aid = int(params["asset_id"])
        if aid not in {p["id"] for p in self.pairs}:
            return self._err(400, "Unknown asset")
        step = {"5s": 5_000, "1m": 60_000}[params.get("interval", "1m")]
        now = int(self.clock() * 1000)
        t = int(params["start_time"]) // step * step
        rows = []
        while t <= now and len(rows) < int(params.get("limit", 800)):
            c = self.price(aid, t)
            rows.append([t, c, c + 0.0001, c - 0.0001, c])
            t += step
        return httpx.Response(200, json=rows)

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def count(self, path: str) -> int:
        return sum(1 for c in self.calls if c[1] == path)

    def _tokens(self, uid: int) -> dict:
        n = next(self.seq)
        access, refresh = f"acc-{uid}-{n}", f"ref-{uid}-{n}"
        self.access[access] = uid
        self.refresh[refresh] = uid
        return {"access_token": access, "refresh_token": refresh, "token_type": "Bearer",
                "expires_in": self.expires_in}

    @staticmethod
    def _err(status: int, message: str, details=None) -> httpx.Response:
        return httpx.Response(status, json={"error": {"message": message, "details": details}})

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/v1")
        body = json.loads(request.content) if request.content else None
        self.calls.append((request.method, path, body, dict(request.headers)))
        forced = self.fail.get(path)
        if forced is not None:
            if isinstance(forced, Exception):
                raise forced
            return forced

        if path in ("/broker/user-auth/email/send-code", "/broker/user-auth/email/login"):
            self.auth_bodies.append(body)
            if body.get("client_id") != CLIENT_ID or body.get("client_secret") != CLIENT_SECRET:
                return self._err(401, "Invalid client credentials")
        if path == "/broker/user-auth/email/send-code" and request.method == "POST":
            self.codes[body["email"]] = "123456"
            return httpx.Response(200, json={"status": True})
        if path == "/broker/user-auth/email/login" and request.method == "POST":
            if self.codes.get(body["email"]) != body["code"]:
                return self._err(400, "Invalid code", {"field": "code"})
            del self.codes[body["email"]]
            uid = self.users[body["email"]]
            return httpx.Response(200, json={**self._tokens(uid),
                                             "user": auth_user(uid, body["email"], self.can_trade), "avatar": None})
        if path == "/broker/user-auth/refresh" and request.method == "POST":
            uid = self.refresh.pop(body.get("refresh_token"), None)  # rotation: old refresh dies
            if uid is None:
                return self._err(401, "Invalid refresh token")
            return httpx.Response(200, json=self._tokens(uid))
        if path == "/broker/user" and request.method == "GET":
            token = request.headers.get("authorization", "").removeprefix("Bearer ")
            uid = self.access.get(token)
            if uid is None:
                return self._err(401, "Authentication failed: Invalid token")
            bal = dict(self.balances)
            if uid in self.demo_balance:
                a = self.demo_balance[uid]
                bal["demo"] = {"available": a, "held": 0, "total": a}
            if uid in self.real_balance:
                r = self.real_balance[uid]
                bal["real"] = {"available": r, "held": 0, "total": r}
            bal["min_trade_amount"] = self.min_trade_amount
            return httpx.Response(200, json={**bal, "id": uid})
        if path == "/broker/user/trades":
            if request.method == "POST" and not self.trading_enabled:
                return self._err(403, "Trading is not enabled for this integration", {"field": "trading"})
            token = request.headers.get("authorization", "").removeprefix("Bearer ")
            uid = self.access.get(token)
            if uid is None:
                return self._err(401, "Authentication failed: Invalid token")
            if request.method == "POST":
                return self.open_trade(uid, body)
            return self.list_trades(uid, dict(request.url.params))
        if path in ("/broker/user/payments/summary", "/broker/user/demo/topup"):
            uid = self.access.get(request.headers.get("authorization", "").removeprefix("Bearer "))
            if uid is None:
                return self._err(401, "Authentication failed: Invalid token")
            if path.endswith("summary"):
                n = self.deposits.get(uid, 0)
                return httpx.Response(200, json={"deposits": {"count": n, "total": 50.0 * n},
                                                 "withdrawals": {"count": 0, "total": 0},
                                                 "last_deposit": {"sum": 50.0, "timestamp": 1793716400000} if n else None})
            demo = self.demo_balance.get(uid, 10000.0)
            if demo > 10:
                return self._err(400, "Demo balance is above the limit", {"code": "DEMO_BALANCE_LIMIT_EXCEEDED", "threshold": 10})
            if self.clock() < self.topup_cooldown_until:
                return self._err(429, "Too early", {"code": "DEMO_TOPUP_COOLDOWN", "retry_after": int(self.topup_cooldown_until - self.clock())})
            self.demo_balance[uid] = 10000.0
            self.topup_cooldown_until = self.clock() + 600
            return httpx.Response(200, json={"credited": round(10000 - demo, 2), "demo": {"available": 10000, "held": 0, "total": 10000}})
        if path == "/broker/widget-sessions" and request.method == "POST":
            token = request.headers.get("authorization", "").removeprefix("Bearer ")
            if self.access.get(token) is None:
                return self._err(401, "Authentication failed: Invalid token")
            if body.get("mode") not in ("deposit", "withdraw") or not str(body.get("origin", "")).startswith("http"):
                return self._err(400, "Validation failed")
            self.widget_requests.append(body)
            return httpx.Response(200, json={"session": f"wss_{next(self.seq)}", "expires_in": 60, "region": "global",
                                             "widget_origins": ["https://binodex.app"], "pay_api": True,
                                             "api_bases": ["https://api.binodex.app/v1"]})
        if path == "/broker/pairs/binary" and request.method == "GET":
            return httpx.Response(200, json=self.pairs)
        if path == "/broker/chart" and request.method == "GET":
            return self.chart(dict(request.url.params))
        return self._err(404, "Not found")


def default_pairs() -> list[dict]:
    """Shapes as returned live on 2026-11-03: market pairs have NO is_otc key."""
    def pair(pid, sym, payout, min_tf, otc=True, sched=0, kind="currency"):
        row = {"digits": 5, "id": pid, "max_payout": payout, "max_timeframe": 3600, "min_timeframe": min_tf,
               "payout": payout, "scheduled_until": sched, "symbol": sym, "type": kind}
        if otc:
            row["is_otc"] = True
        return row
    return [
        pair(24580260, "EUR/USD", 92, 60, otc=False),            # market twin of the next one
        pair(1605169136, "EUR/USD", 96, 5),
        pair(364060136, "GBP/USD", 96, 5),
        pair(759228819, "USD/JPY", 95, 5),
        pair(1775154181, "USD/CAD", 95, 5),
        pair(1430524430, "AUD/USD", 94, 5),
        pair(237831086, "NZD/USD", 93, 5),
        pair(210684974, "BTC", 88, 5, kind="cryptocurrency"),
        pair(1435321885, "EUR/GBP", 83, 5),                       # below MIN_PAYOUT 85
        pair(111, "SLOW/OTC", 95, 30),                            # does not allow 15s
        pair(222, "SHUT/OTC", 95, 5, sched=1793720000),           # scheduled: closed now
    ]



def _ts(fake, seconds: float):
    return int(seconds * 1000) if fake.ts_ms else int(seconds)


def _open_trade(self, uid: int, body: dict) -> httpx.Response:
    if self.reject_next:
        status, msg = self.reject_next.pop(0)
        return self._err(status, msg)
    pair = next((p for p in self.pairs if p["id"] == body.get("asset_id")), None)
    if pair is None:
        return self._err(400, "Unknown asset")
    if not (pair["min_timeframe"] <= body["duration"] <= pair["max_timeframe"]):
        return self._err(400, "Invalid duration")
    if body["amount"] < self.min_trade_amount:
        return self._err(400, "Amount is below minimum")
    real = body.get("is_demo") is False
    bal = self.real_balance.setdefault(uid, 0.0) if real else self.demo_balance.setdefault(uid, 10000.0)
    if body["amount"] > bal:
        return self._err(400, "Insufficient balance")
    mode = self.lose_response.pop(0) if self.lose_response else None
    if mode == "before_create":
        raise httpx.ConnectError("connection reset")
    now = self.clock()
    tid = next(self.trade_seq)
    t = {"id": tid, "uid": uid, "asset_id": pair["id"], "action": body["action"], "amount": body["amount"],
         "payout": pair["payout"], "open_price": 1.14, "open": now, "close": now + body["duration"],
         "is_demo": body.get("is_demo") is True, "source": self.source, "broker_client_id": CLIENT_ID,
         "symbol": pair["symbol"]}
    self.trades[tid] = t
    (self.real_balance if real else self.demo_balance)[uid] = bal - body["amount"]
    if mode == "after_create":
        raise httpx.ReadTimeout("response lost")
    out = {k: t[k] for k in ("id", "asset_id", "action", "amount", "payout", "open_price", "symbol", "source",
                              "broker_client_id")}
    out.update(potential_profit=round(t["amount"] * t["payout"] / 100, 2), open_timestamp=_ts(self, t["open"]),
               close_timestamp=_ts(self, t["close"]),
               is_demo=False if self.report_real else (not t["is_demo"]) if self.report_flip else t["is_demo"])
    return httpx.Response(200, json=out)


def _settle(self, t: dict) -> None:
    if "profit" in t:
        return
    script = self.outcomes.get(t["uid"])
    if script:
        result = script.pop(0)
    else:   # no script: decide by the fake's own OTC quotes, like a real binary option
        p0, p1 = self.price(t["asset_id"], int(t["open"] * 1000)), self.price(t["asset_id"], int(t["close"] * 1000))
        result = "refund" if p0 == p1 else "win" if (p1 > p0) == (t["action"] == "up") else "loss"
    t["profit"] = round(t["amount"] * t["payout"] / 100, 2) if result == "win" else -t["amount"] if result == "loss" else 0.0
    t["close_price"] = 1.15 if (result == "win") == (t["action"] == "up") else 1.13
    if result == "refund":
        t["close_price"] = t["open_price"]
    side = self.demo_balance if t["is_demo"] else self.real_balance
    side[t["uid"]] = side.get(t["uid"], 0) + t["amount"] + t["profit"]


def _list_trades(self, uid: int, params: dict) -> httpx.Response:
    if self.trade_history_fail is not None:
        if isinstance(self.trade_history_fail, Exception):
            raise self.trade_history_fail
        return self.trade_history_fail
    now = self.clock()
    rows = []
    for t in sorted(self.trades.values(), key=lambda x: -x["id"]):
        if t["uid"] != uid:
            continue
        if params.get("is_demo") == "true" and not t["is_demo"] or params.get("is_demo") == "false" and t["is_demo"]:
            continue
        closed = t["close"] <= now
        if closed:
            _settle(self, t)
        if params.get("status") == "open" and closed or params.get("status") == "closed" and not closed:
            continue
        row = {k: t[k] for k in ("id", "asset_id", "action", "amount", "payout", "open_price", "is_demo", "source",
                                 "broker_client_id", "symbol")}
        row.update(open_timestamp=_ts(self, t["open"]), close_timestamp=_ts(self, t["close"]))
        if closed:
            row.update(profit=t["profit"], close_price=t["close_price"])
        else:
            row["potential_profit"] = round(t["amount"] * t["payout"] / 100, 2)
        rows.append(row)
    off, lim = int(params.get("offset", 0)), int(params.get("limit", 50))
    return httpx.Response(200, json={"trades": rows[off:off + lim]})


FakeBinoDex.open_trade = _open_trade
FakeBinoDex.list_trades = _list_trades
