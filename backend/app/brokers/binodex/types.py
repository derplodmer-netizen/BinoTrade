"""Response shapes of the BinoDex Broker API.

Every field here is copied from the official broker-web `src/lib/types.ts`
(commit b571ff8). Parsing is strict about fields the integration relies on and
tolerant about everything else, so a new field on the BinoDex side does not
break Kairo, while a missing required field is reported as BinoDexBadResponse.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .errors import BinoDexBadResponse


def _req(data: Any, key: str, kind: type | tuple[type, ...], where: str):
    if not isinstance(data, dict) or key not in data:
        raise BinoDexBadResponse(f"{where}: field '{key}' is missing")
    value = data[key]
    if kind is float and isinstance(value, int) and not isinstance(value, bool):
        return float(value)
    if not isinstance(value, kind) or (isinstance(value, bool) and kind is not bool):
        raise BinoDexBadResponse(f"{where}: field '{key}' has type {type(value).__name__}")
    return value


@dataclass(frozen=True)
class Level:
    code: str
    rank: int

    @classmethod
    def parse(cls, data: Any) -> "Level":
        if not isinstance(data, dict):
            return cls(code="", rank=0)
        return cls(code=str(data.get("code") or ""), rank=int(data.get("rank") or 0))


@dataclass(frozen=True)
class Restrictions:
    """BrokerAuthUser.restrictions in broker-web."""
    can_trade: bool
    is_islamic_account: bool
    otc_disabled: bool
    market_disabled: bool
    assets_disabled: tuple[str, ...]

    @classmethod
    def parse(cls, data: Any) -> "Restrictions":
        if not isinstance(data, dict):
            # Unknown restrictions must never be read as "allowed".
            return cls(can_trade=False, is_islamic_account=False, otc_disabled=True,
                       market_disabled=True, assets_disabled=())
        disabled = data.get("assets_disabled") if isinstance(data.get("assets_disabled"), dict) else {}
        lst = disabled.get("list") if isinstance(disabled.get("list"), list) else []
        return cls(can_trade=data.get("can_trade") is True,
                   is_islamic_account=data.get("is_islamic_account") is True,
                   otc_disabled=disabled.get("otc") is True,
                   market_disabled=disabled.get("market") is True,
                   assets_disabled=tuple(str(x) for x in lst))

    def to_dict(self) -> dict:
        return {"can_trade": self.can_trade, "is_islamic_account": self.is_islamic_account,
                "assets_disabled": {"otc": self.otc_disabled, "market": self.market_disabled,
                                    "list": list(self.assets_disabled)}}


@dataclass(frozen=True)
class AuthUser:
    """BrokerAuthUser in broker-web: returned only by login / oauth token."""
    id: int
    email: str
    nickname: str
    country: str | None
    is_verified: bool
    is_partner_client: bool
    level: Level
    restrictions: Restrictions
    raw: dict = field(repr=False, compare=False, default_factory=dict)

    @classmethod
    def parse(cls, data: Any) -> "AuthUser":
        where = "user"
        uid = _req(data, "id", int, where)
        return cls(id=uid, email=str(data.get("email") or ""), nickname=str(data.get("nickname") or ""),
                   country=data.get("country") if isinstance(data.get("country"), str) else None,
                   is_verified=data.get("is_verified") is True,
                   is_partner_client=data.get("is_partner_client") is True,
                   level=Level.parse(data.get("level")),
                   restrictions=Restrictions.parse(data.get("restrictions")),
                   raw=dict(data))


@dataclass(frozen=True)
class TokenPair:
    access_token: str
    refresh_token: str
    expires_in: int

    @classmethod
    def parse(cls, data: Any, where: str = "token") -> "TokenPair":
        access = _req(data, "access_token", str, where)
        refresh = _req(data, "refresh_token", str, where)
        if not access or not refresh:
            raise BinoDexBadResponse(f"{where}: empty token")
        expires = data.get("expires_in")
        # broker-web keeps the access cookie for 1 hour; use that when the field is absent.
        expires_in = int(expires) if isinstance(expires, (int, float)) and expires > 0 else 3600
        return cls(access_token=access, refresh_token=refresh, expires_in=expires_in)


@dataclass(frozen=True)
class LoginResult:
    tokens: TokenPair
    user: AuthUser

    @classmethod
    def parse(cls, data: Any) -> "LoginResult":
        tokens = TokenPair.parse(data, "login")
        if not isinstance(data.get("user"), dict):
            raise BinoDexBadResponse("login: field 'user' is missing")
        return cls(tokens=tokens, user=AuthUser.parse(data["user"]))


@dataclass(frozen=True)
class Balance:
    available: float
    held: float
    total: float

    @classmethod
    def parse(cls, data: Any, where: str) -> "Balance":
        return cls(available=_req(data, "available", float, where), held=_req(data, "held", float, where),
                   total=_req(data, "total", float, where))


@dataclass(frozen=True)
class BrokerUser:
    """BrokerUser in broker-web: GET /broker/user."""
    id: int
    level: Level
    min_trade_amount: float
    real: Balance
    demo: Balance

    @classmethod
    def parse(cls, data: Any) -> "BrokerUser":
        where = "broker/user"
        return cls(id=_req(data, "id", int, where), level=Level.parse(data.get("level")),
                   min_trade_amount=_req(data, "min_trade_amount", float, where),
                   real=Balance.parse(data.get("real"), where + ".real"),
                   demo=Balance.parse(data.get("demo"), where + ".demo"))


MIN_TRADE_SEC = 15   # Broker API doc + broker-web trade-room.tsx MIN_TRADE_SEC


@dataclass(frozen=True)
class BinaryPair:
    """BinaryPair in broker-web: element of GET /broker/pairs/binary.

    Live API (2026-11-03): market pairs have no `is_otc` key at all, OTC pairs carry
    `is_otc: true`, and the same symbol (e.g. EUR/USD) exists as both with different ids.
    `id` is the only unique key.
    """
    id: int
    symbol: str
    type: str
    digits: int
    payout: int
    max_payout: int
    min_timeframe: int
    max_timeframe: int
    scheduled_until: int
    is_otc: bool

    @classmethod
    def parse(cls, data: Any) -> "BinaryPair":
        where = "pairs/binary"
        return cls(id=_req(data, "id", int, where), symbol=_req(data, "symbol", str, where),
                   type=str(data.get("type") or ""), digits=int(data.get("digits") or 0),
                   payout=int(_req(data, "payout", float, where)),
                   max_payout=int(data.get("max_payout") or data["payout"]),
                   min_timeframe=int(_req(data, "min_timeframe", float, where)),
                   max_timeframe=int(_req(data, "max_timeframe", float, where)),
                   scheduled_until=int(data.get("scheduled_until") or 0),
                   is_otc=data.get("is_otc") is True)

    @property
    def market_open(self) -> bool:
        # broker-web trade-room.tsx: marketOpen = scheduled_until === 0
        return self.scheduled_until == 0

    def allows_expiry(self, seconds: int) -> bool:
        # Broker API doc: "The shortest OTC window is 15 seconds; a shorter one is refused", although the
        # live list showed min_timeframe 5 on OTC pairs (2026-11-03). The stricter of the two wins.
        return max(self.min_timeframe, MIN_TRADE_SEC) <= seconds <= self.max_timeframe


@dataclass(frozen=True)
class Candle:
    """[open_time_ms, open, high, low, close] — live API sends arrays without volume."""
    t: int
    o: float
    h: float
    l: float  # noqa: E741
    c: float


def parse_candles(data: Any) -> list[Candle]:
    if isinstance(data, dict):
        for key in ("candles", "data", "klines"):          # same fallbacks as broker-web lib/chart.ts
            if isinstance(data.get(key), list):
                return parse_candles(data[key])
        raise BinoDexBadResponse("chart: expected an array of candles")
    if not isinstance(data, list):
        raise BinoDexBadResponse("chart: expected an array of candles")
    out: list[Candle] = []
    for row in data:
        try:
            if isinstance(row, (list, tuple)) and len(row) >= 5:
                t, o, h, lo, c = (float(x) for x in row[:5])
            elif isinstance(row, dict):
                t, o, h, lo, c = (float(row.get(a, row.get(b))) for a, b in
                                  (("t", "time"), ("o", "open"), ("h", "high"), ("l", "low"), ("c", "close")))
            else:
                continue
        except (TypeError, ValueError):
            continue
        if c > 0 and t > 0:
            out.append(Candle(int(t), o, h, lo, c))
    out.sort(key=lambda x: x.t)
    return out


def ts_seconds(value: Any) -> float | None:
    """BinoDex timestamps: chart uses milliseconds (live); trade timestamps are not documented,
    so both units are accepted (values above 1e12 are milliseconds)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        return None
    return value / 1000.0 if value > 1e12 else float(value)


@dataclass(frozen=True)
class BrokerTrade:
    """OpenTrade / ClosedTrade in broker-web src/lib/types.ts.

    Open trades have potential_profit and no close_price/profit; closed trades have profit and
    close_price. `is_demo`, `source` and `broker_client_id` are optional in broker-web.
    """
    id: int
    asset_id: int
    action: str                 # up | down
    amount: float
    payout: int
    open_price: float
    open_ts: float | None
    close_ts: float | None
    is_demo: bool | None
    source: str | None
    broker_client_id: str | None
    symbol: str | None
    profit: float | None        # closed trades only
    close_price: float | None   # closed trades only
    raw: dict = field(repr=False, compare=False, default_factory=dict)

    @property
    def closed(self) -> bool:
        return self.profit is not None

    @classmethod
    def parse(cls, data: Any, where: str = "trade") -> "BrokerTrade":
        action = _req(data, "action", str, where)
        if action not in ("up", "down"):
            raise BinoDexBadResponse(f"{where}: unexpected action {action!r}")
        is_demo = data.get("is_demo")
        profit = data.get("profit")
        close_price = data.get("close_price")
        return cls(id=_req(data, "id", int, where), asset_id=_req(data, "asset_id", int, where), action=action,
                   amount=_req(data, "amount", float, where), payout=int(data.get("payout") or 0),
                   open_price=_req(data, "open_price", float, where),
                   open_ts=ts_seconds(data.get("open_timestamp")), close_ts=ts_seconds(data.get("close_timestamp")),
                   is_demo=is_demo if isinstance(is_demo, bool) else None,
                   source=data.get("source") if isinstance(data.get("source"), str) else None,
                   broker_client_id=data.get("broker_client_id") if isinstance(data.get("broker_client_id"), str) else None,
                   symbol=data.get("symbol") if isinstance(data.get("symbol"), str) else None,
                   profit=float(profit) if isinstance(profit, (int, float)) and not isinstance(profit, bool) else None,
                   close_price=float(close_price) if isinstance(close_price, (int, float)) and not isinstance(close_price, bool) else None,
                   raw=dict(data))


def parse_trades(data: Any) -> list[BrokerTrade]:
    """GET /broker/user/trades -> {"trades": [...]} (broker-web api/trades/route.ts)."""
    if not isinstance(data, dict) or not isinstance(data.get("trades"), list):
        raise BinoDexBadResponse("user/trades: expected {trades: [...]}")
    return [BrokerTrade.parse(row, "user/trades") for row in data["trades"]]
