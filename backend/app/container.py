"""Wiring of long-lived components. One Container per process (API or worker)."""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

from .brokers.base import BrokerAdapter
from .brokers.hub import MarketHub
from .brokers.mock import MockBrokerAdapter
from .core.config import Settings
from .repositories.tokens_sql import SqlTokenStore
from .repositories.trading_sql import SqlTradingStore
from .services.runtime import RuntimeSettings
from .tokens.service import TokenService

log = logging.getLogger("container")


@dataclass
class Container:
    settings: Settings
    runtime: RuntimeSettings
    tokens: TokenService
    trading_store: SqlTradingStore
    adapters: dict[str, BrokerAdapter] = field(default_factory=dict)
    market: BrokerAdapter | None = None            # source of catalog and candles for signals and charts
    binodex_client: object | None = None
    accounts: object | None = None                 # BrokerAccountService
    partner: object | None = None                  # PartnerApiClient
    catalog: object | None = None
    feed: object | None = None
    guard: object | None = None
    engine: object | None = None                   # TradingEngine (executor process only)
    bot: object | None = None
    notifier: object | None = None
    bybit: object | None = None                    # futures quotes (Bybit linear), created on first use

    @property
    def mode(self) -> str:
        return "mock" if self.settings.mock_mode else ("binodex" if self.settings.binodex_configured else "none")

    async def aclose(self) -> None:
        for c in (self.binodex_client, self.partner, self.bybit):
            if c is not None:
                try:
                    await c.aclose()
                except Exception:
                    pass
        if self.bot is not None:
            try:
                await self.bot.session.close()
            except Exception:
                pass


def build_container(settings: Settings) -> Container:
    c = Container(settings=settings, runtime=RuntimeSettings(settings), tokens=TokenService(SqlTokenStore()),
                  trading_store=SqlTradingStore())

    if settings.mock_mode:
        mock = MockBrokerAdapter()
        c.adapters = {"mock": mock}
        c.market = mock
        log.warning("MOCK_MODE: synthetic quotes and results, no real broker is contacted")
        return c

    if not settings.binodex_configured:
        log.warning("Binodex is not configured and MOCK_MODE is off: trading features are unavailable")
        return c

    from .brokers.binodex.accounts import BrokerAccountService
    from .brokers.binodex.adapter import BinodexAdapter, CandleSource
    from .brokers.binodex.broker import BinoDexBroker
    from .brokers.binodex.client import BinoDexClient
    from .brokers.binodex.crypto import TokenCipher
    from .brokers.binodex.market import BinoDexFeed, OtcCatalog
    from .brokers.binodex.partner_api import PartnerApiClient
    from .brokers.binodex.real_guard import RealGuard

    client = BinoDexClient(settings.binodex_client_id, settings.binodex_client_secret, settings.binodex_api_url)
    partner = PartnerApiClient(settings.binodex_partner_api_key, settings.binodex_partner_api_url,
                               settings.binodex_platform_url) if settings.binodex_partner_api_key else None
    accounts = BrokerAccountService(client, TokenCipher(settings.encryption_keys), settings.binodex_partner_code,
                                    require_partner_client=settings.require_partner,
                                    partner_api=partner)
    async def on_new_deposits(user_id: int, external_user_id: int, deposits: list) -> None:
        from .tokens.service import parse_tiers, tokens_for_deposit
        eff = await c.runtime.effective()
        tiers = parse_tiers(settings.deposit_token_tiers)
        for n, amount in deposits:
            # tier by the deposit amount; the flat admin bonus only when Binodex gave no amounts
            tokens = tokens_for_deposit(amount, tiers) if amount is not None else eff.deposit_bonus_tokens
            if tokens == 0 and amount is not None and amount >= settings.deposit_welcome_min_usd:
                # below the first tier: the one-time welcome bonus instead
                res = await c.tokens.deposit_welcome(user_id, external_user_id, settings.deposit_welcome_tokens)
                if res is not None and res.applied:
                    log.info("welcome deposit bonus: user=%s amount=%s +%s", user_id, amount, settings.deposit_welcome_tokens)
                continue
            res = await c.tokens.deposit_bonus_nth(user_id, external_user_id, n, tokens)
            if res is not None and res.applied:
                log.info("deposit bonus: user=%s deposit #%s amount=%s +%s tokens", user_id, n, amount, tokens)
    accounts.on_new_deposits = on_new_deposits
    catalog = OtcCatalog(client, settings.default_expiry, settings.min_asset_payout,
                         settings.binodex_pairs_refresh_sec, allow_market=settings.binodex_allow_market_pairs)
    feed = BinoDexFeed(client, catalog, MarketHub(), settings.binodex_watchlist_size, settings.binodex_poll_sec)
    candles = CandleSource(client)
    demo = BinoDexBroker(accounts, catalog, feed, settings.binodex_client_id, stale_sec=20, is_demo=True)
    c.adapters = {"demo": BinodexAdapter(demo, catalog, feed, candles)}
    guard = RealGuard(settings)
    if settings.binodex_real_trading and settings.real_trading_enabled:
        real = BinoDexBroker(accounts, catalog, feed, settings.binodex_client_id, stale_sec=20, is_demo=False,
                             guard=guard)
        c.adapters["real"] = BinodexAdapter(real, catalog, feed, candles)
    c.market = c.adapters["demo"]
    c.binodex_client, c.accounts, c.partner, c.catalog, c.feed, c.guard = client, accounts, partner, catalog, feed, guard
    return c


def build_engine(c: Container):
    from .trading.engine import TradingEngine

    async def rules():
        return await c.runtime.effective()

    async def real_allowed(user_id: int) -> bool:
        if not c.settings.real_allowed(user_id):
            return False
        if c.guard is not None:
            return await c.guard.accepted(user_id)
        return False

    c.engine = TradingEngine(c.trading_store, c.adapters, rules, real_allowed)
    return c.engine
