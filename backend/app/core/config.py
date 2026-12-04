"""Environment configuration of BinoTrade.

Every value can be set through the environment or a `.env` file. Names of variables inherited from
KAIRO VISION PRODUCTION are kept. Three were renamed; their old names are still accepted:
    OWNER_TELEGRAM_ID  <- ADMIN_TELEGRAM_ID
    APP_NAME           <- BRAND_NAME
    MIN_ASSET_PAYOUT   <- MIN_PAYOUT, BINODEX_MIN_PAYOUT

Values here are HARD CEILINGS. The admin panel can make limits stricter at runtime (SystemSetting),
never looser — see app/core/runtime_rules.py.
"""
from __future__ import annotations

from decimal import Decimal
from functools import lru_cache

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore",
                                      populate_by_name=True)

    # --- Branding (one place) ---
    app_name: str = Field("BinoTrade", validation_alias=AliasChoices("APP_NAME", "BRAND_NAME"))

    # --- Telegram ---
    bot_token: str = ""
    admin_bot_token: str = ""                    # optional separate admin bot; empty = admin menu in the main bot
    owner_telegram_id: int = Field(0, validation_alias=AliasChoices("OWNER_TELEGRAM_ID", "ADMIN_TELEGRAM_ID"))
    webapp_url: str = ""                         # https://app.example.com/
    webhook_url: str = ""                        # https://api.example.com  (path is added by the app)
    webhook_secret: str = ""                     # X-Telegram-Bot-Api-Secret-Token
    support_username: str = "support"
    init_data_ttl_sec: int = 86400

    # --- Server ---
    debug: bool = False
    dev_user_id: int = 0                         # only with DEBUG=true and no BOT_TOKEN
    log_level: str = "INFO"
    cors_origins: str = ""                       # comma-separated; empty = WEBAPP_URL origin only
    rate_limit: str = "60/minute"                # per user, per route group

    # --- Storage ---
    database_url: str = "postgresql+asyncpg://binotrade:binotrade@localhost:5432/binotrade"
    redis_url: str = ""                          # optional: shared rate limits and market cache

    # --- Security ---
    jwt_secret: str = ""                         # signs short-lived API session tokens
    jwt_ttl_sec: int = 3600
    app_encryption_key: str = ""                 # Fernet key(s) for app secrets; falls back to BINODEX_TOKEN_KEY

    # --- Modes ---
    mock_mode: bool = False                      # MockBrokerAdapter, synthetic quotes, never real money
    ticker_examples: bool = False                # fill a quiet ticker with example lines (marked "Пример")

    # --- Trading switches (hard ceilings) ---
    auto_trading_enabled: bool = True
    real_trading_enabled: bool = False
    signal_mode_enabled: bool = True
    min_asset_payout: int = Field(80, validation_alias=AliasChoices("MIN_ASSET_PAYOUT", "MIN_PAYOUT",
                                                                     "BINODEX_MIN_PAYOUT"))
    default_expiry: int = Field(60, validation_alias=AliasChoices("DEFAULT_EXPIRY", "BINODEX_EXPIRY_SEC"))  # seconds
    allowed_expiries: str = "15,30,60,120,180,240,300,900"
    min_stake: Decimal = Decimal("1")
    max_stake: Decimal = Decimal("100")
    max_session_loss: Decimal = Decimal("100")
    max_daily_loss: Decimal = Decimal("200")
    max_trades_per_session: int = 20
    max_session_duration: int = 3600             # seconds
    max_balance_share: Decimal = Decimal("0.05")  # largest stake as a share of the account balance
    min_trade_interval_sec: int = 10             # frequency limit between two trades of one user
    signal_decision_window: int = 10             # seconds

    # --- Tokens ---
    welcome_tokens: int = 60
    referral_tokens: int = 50
    signal_token_cost: int = 1
    auto_trade_token_cost: int = 5               # per started session
    deposit_bonus_tokens: int = 0                # flat bonus per new confirmed deposit; 0 = off
    # Tokens per deposit by its amount: "min_usd:tokens,..." ascending; below the first step nothing is credited.
    deposit_token_tiers: str = "50:20,100:60,200:140,400:320,750:720,1000:1200,2500:3500,5000:10000,10000:25000"
    deposit_popular_tier: int = 400              # the step marked "Популярный" on the Tokens tab
    # Welcome bonus: a deposit from this amount up to the first tier earns it once per Binodex account
    deposit_welcome_min_usd: int = 10
    deposit_welcome_tokens: int = 10
    # Managed trading for users who never changed the switch: on = an experienced trader may trade their account
    # (demo, and real once the user accepted real-trading risks), capped by MANAGED_DEFAULT_MAX_STAKE.
    managed_default_on: bool = True
    managed_default_max_stake: Decimal = Decimal("5")
    deposit_tokens_per_usd: int = 1              # plus this many tokens per whole USD deposited; 0 = off

    # --- Binodex (names from KAIRO VISION PRODUCTION) ---
    binodex_client_id: str = ""
    binodex_client_secret: str = ""
    binodex_api_url: str = "https://api.binodex.app/v1"
    binodex_platform_url: str = "https://binodex.app"
    binodex_token_key: str = ""
    binodex_partner_code: str = ""
    binodex_partner_api_key: str = ""            # Partner API (read-only): stats, attribution, PnL cards, snapshots
    binodex_partner_api_url: str = "https://api.binopartner.com/v1"
    binodex_oauth_redirect_uri: str = ""         # e.g. https://api.example.com/api/v1/broker/oauth/callback
    binodex_require_partner_client: bool = False
    # Referral-only access: the app opens only for users registered in Binodex through this link.
    binodex_ref_link: str = ""                   # e.g. https://binodex.app?r=ABC123 (Partner API -> /ref)
    access_requires_referral: bool = True
    # Let-in lists (comma-separated), e.g. for a blogger whose account was not created through the referral link:
    #  ACCESS_ALLOW_TG_IDS      — these Telegram users get full access without linking Binodex at all;
    #  ACCESS_ALLOW_BINODEX_IDS — these Binodex trader ids count as "registered through the link" once linked.
    access_allow_tg_ids: str = ""
    access_allow_binodex_ids: str = ""

    @staticmethod
    def _ids(raw: str) -> set[int]:
        return {int(x) for x in (raw or "").replace(";", ",").split(",") if x.strip().isdigit()}

    def allowed_tg(self, telegram_id: int) -> bool:
        return telegram_id in self._ids(self.access_allow_tg_ids)

    def allowed_binodex(self, trader_id: int | None) -> bool:
        return trader_id is not None and trader_id in self._ids(self.access_allow_binodex_ids)
    binodex_mode: str = "demo"                   # legacy switch; only "demo" accepted, REAL uses BINODEX_REAL_TRADING
    binodex_real_trading: bool = False
    binodex_real_users: str = ""
    binodex_real_max_stake: float = 0.0
    binodex_real_daily_loss: float = 0.0
    binodex_pairs_refresh_sec: int = 60
    binodex_watchlist_size: int = 6
    binodex_poll_sec: float = 2.5
    binodex_allow_market_pairs: bool = False     # trading on non-OTC pairs is not verified through the API

    @field_validator("binodex_client_id", "binodex_client_secret", "binodex_token_key", "app_encryption_key",
                     "binodex_partner_api_key", "bot_token", "admin_bot_token", "jwt_secret", "webhook_secret",
                     mode="before")
    @classmethod
    def _strip_secret(cls, v):
        """Values pasted into Railway often carry spaces, line breaks or quotes; Binodex then answers
        'Invalid client credentials'. Strip them."""
        if isinstance(v, str):
            v = v.strip().strip('"').strip("'").strip()
        return v

    # ------------------------------------------------------------------ derived
    @property
    def binodex_configured(self) -> bool:
        return bool(self.binodex_client_id and self.binodex_client_secret)

    @property
    def expiries(self) -> list[int]:
        out = sorted({int(x) for x in self.allowed_expiries.replace(" ", "").split(",") if x.strip().isdigit()})
        return [e for e in out if e >= 15] or [60]

    @property
    def real_user_ids(self) -> set[int]:
        return {int(x) for x in self.binodex_real_users.replace(" ", "").split(",") if x.strip().lstrip("-").isdigit()}

    def real_allowed(self, user_id: int) -> bool:
        ids = self.real_user_ids
        return (not self.mock_mode and self.binodex_configured and self.binodex_real_trading
                and self.real_trading_enabled and (not ids or user_id in ids))

    @property
    def binodex_real_terms_mode(self) -> bool:
        return self.binodex_real_trading and self.real_trading_enabled

    @property
    def encryption_keys(self) -> str:
        return self.app_encryption_key or self.binodex_token_key

    @property
    def cors_list(self) -> list[str]:
        if self.cors_origins:
            return [o.strip().rstrip("/") for o in self.cors_origins.split(",") if o.strip()]
        if self.webapp_url:
            from urllib.parse import urlsplit
            u = urlsplit(self.webapp_url)
            return [f"{u.scheme}://{u.netloc}"]
        return []

    @property
    def require_partner(self) -> bool:
        """Linking a Binodex account that is not attributed to the partner is refused."""
        return self.binodex_require_partner_client or (self.access_requires_referral and not self.mock_mode)

    def production_problems(self) -> list[str]:
        """Refuse to start with unsafe combinations (checked at startup)."""
        out = []
        if self.access_requires_referral and self.binodex_configured and not self.mock_mode:
            if not self.binodex_ref_link.startswith("https://"):
                out.append("BINODEX_REF_LINK (https://...) is required when ACCESS_REQUIRES_REFERRAL=true")
        if self.bot_token and self.webhook_url and not self.webhook_secret:
            out.append("WEBHOOK_SECRET is required with WEBHOOK_URL (without it every Telegram update is refused)")
        if self.dev_user_id and self.bot_token:
            out.append("DEV_USER_ID must not be set together with BOT_TOKEN")
        if self.dev_user_id and not self.debug:
            out.append("DEV_USER_ID works only with DEBUG=true")
        if self.binodex_mode != "demo":
            out.append("BINODEX_MODE accepts only 'demo'; real trading is BINODEX_REAL_TRADING + REAL_TRADING_ENABLED")
        if self.binodex_configured and not self.encryption_keys:
            out.append("BINODEX_TOKEN_KEY (or APP_ENCRYPTION_KEY) is required when Binodex is configured")
        if not self.jwt_secret and (not self.debug or self.bot_token):
            out.append("JWT_SECRET is required (only local DEBUG without BOT_TOKEN may omit it)")
        if self.jwt_secret and len(self.jwt_secret) < 32:
            out.append("JWT_SECRET must be at least 32 characters")
        if self.mock_mode and self.real_trading_enabled:
            out.append("MOCK_MODE cannot be combined with REAL_TRADING_ENABLED")
        return out


@lru_cache
def get_settings() -> Settings:
    return Settings()
