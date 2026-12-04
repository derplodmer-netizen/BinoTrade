"""BinoTrade database models (SQLAlchemy 2.x, PostgreSQL).

Conventions:
  * money: Numeric(18, 2) <-> Decimal; prices: Numeric(24, 8); never float for money;
  * time: timezone-aware UTC;
  * users.id is the Telegram user id (as in KAIRO VISION PRODUCTION), verified through initData;
  * Binodex adapter tables (broker_accounts, binodex_orders) keep the Kairo shape so the ported code works
    unchanged; the order journal keeps integer cents, exactly as the original.
"""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import (JSON, BigInteger, Boolean, CheckConstraint, DateTime, Float, ForeignKey, Index, Integer,
                        Numeric, String, Text, UniqueConstraint)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

MONEY = Numeric(18, 2)
PRICE = Numeric(24, 8)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


def _ts(**kw):
    return mapped_column(DateTime(timezone=True), **kw)


# ============================================================================ users & roles
class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)          # Telegram user id
    username: Mapped[str | None] = mapped_column(String(64), index=True)
    first_name: Mapped[str | None] = mapped_column(String(128))
    last_name: Mapped[str | None] = mapped_column(String(128))
    language: Mapped[str | None] = mapped_column(String(8))
    photo_url: Mapped[str | None] = mapped_column(Text)
    ref_code: Mapped[str] = mapped_column(String(16), unique=True)
    referrer_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), index=True)
    is_blocked: Mapped[bool] = mapped_column(Boolean, default=False)
    block_reason: Mapped[str | None] = mapped_column(Text)
    bot_blocked: Mapped[bool] = mapped_column(Boolean, default=False)      # user blocked the bot
    kill_switch: Mapped[bool] = mapped_column(Boolean, default=False)      # personal auto-trade stop
    # Kairo-compatible bag used by RealGuard: real_terms, real_loss_limit
    settings: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = _ts(default=utcnow, index=True)
    last_seen_at: Mapped[datetime | None] = _ts()


class UserRole(Base):
    __tablename__ = "user_roles"
    __table_args__ = (CheckConstraint("role in ('OWNER','ADMIN','SUPPORT')", name="ck_user_roles_role"),)

    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    role: Mapped[str] = mapped_column(String(16))
    granted_by: Mapped[int | None] = mapped_column(BigInteger)
    granted_at: Mapped[datetime] = _ts(default=utcnow)


class UserSettings(Base):
    __tablename__ = "user_settings"

    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    notifications: Mapped[bool] = mapped_column(Boolean, default=True)
    signal_alerts: Mapped[bool] = mapped_column(Boolean, default=False)
    language: Mapped[str] = mapped_column(String(8), default="ru")
    updated_at: Mapped[datetime] = _ts(default=utcnow, onupdate=utcnow)


# ============================================================================ broker
class BrokerAccount(Base):
    """Linked Binodex account (Kairo shape). Tokens encrypted with TokenCipher; never sent to the client.
    BrokerToken from the spec is folded in here: one row = one account = one token pair."""
    __tablename__ = "broker_accounts"
    __table_args__ = (UniqueConstraint("broker", "external_user_id", name="uq_broker_external_user"),)

    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    broker: Mapped[str] = mapped_column(String(16), primary_key=True)
    external_user_id: Mapped[int] = mapped_column(BigInteger)
    email: Mapped[str] = mapped_column(String(255))
    access_token_enc: Mapped[str] = mapped_column(Text)
    refresh_token_enc: Mapped[str] = mapped_column(Text)
    access_expires_at: Mapped[datetime] = _ts()
    profile: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(16), default="active")      # active | relink_required
    link_method: Mapped[str] = mapped_column(String(8), default="otp")     # otp | oauth
    is_partner_client: Mapped[bool | None] = mapped_column(Boolean)
    real_total_cents: Mapped[int | None] = mapped_column(BigInteger)
    demo_total_cents: Mapped[int | None] = mapped_column(BigInteger)
    balance_checked_at: Mapped[datetime | None] = _ts()
    deposits_count: Mapped[int | None] = mapped_column(Integer)
    deposits_total_cents: Mapped[int | None] = mapped_column(BigInteger)   # lifetime deposit sum (payments summary)
    linked_at: Mapped[datetime] = _ts(default=utcnow)
    updated_at: Mapped[datetime] = _ts(default=utcnow, onupdate=utcnow)


class BrokerSession(Base):
    """One linking attempt (OTP or OAuth). Audit and abuse limits; no secrets stored."""
    __tablename__ = "broker_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), index=True)
    broker: Mapped[str] = mapped_column(String(16), default="binodex")
    method: Mapped[str] = mapped_column(String(8))                          # otp | oauth
    email_masked: Mapped[str | None] = mapped_column(String(255))
    state_hash: Mapped[str | None] = mapped_column(String(64), unique=True)  # sha256 of the OAuth state
    status: Mapped[str] = mapped_column(String(16), default="started")       # started | linked | failed | expired
    error: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = _ts(default=utcnow, index=True)
    finished_at: Mapped[datetime | None] = _ts()


class Asset(Base):
    """Instrument catalog (unified). Binodex rows: broker='binodex', asset_id = Binodex id (the only unique key)."""
    __tablename__ = "assets"

    broker: Mapped[str] = mapped_column(String(16), primary_key=True)
    asset_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    symbol: Mapped[str] = mapped_column(String(32), index=True)
    type: Mapped[str] = mapped_column(String(32), default="")              # currency | index | cryptocurrency | ...
    market: Mapped[str] = mapped_column(String(16), default="options")     # options | futures | forex
    is_otc: Mapped[bool] = mapped_column(Boolean, default=False)
    digits: Mapped[int] = mapped_column(Integer, default=0)
    payout: Mapped[int] = mapped_column(Integer, default=0)
    max_payout: Mapped[int] = mapped_column(Integer, default=0)
    min_timeframe: Mapped[int] = mapped_column(Integer, default=0)
    max_timeframe: Mapped[int] = mapped_column(Integer, default=0)
    scheduled_until: Mapped[int] = mapped_column(BigInteger, default=0)
    listed: Mapped[bool] = mapped_column(Boolean, default=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)           # admin switch
    updated_at: Mapped[datetime] = _ts(default=utcnow, onupdate=utcnow)


class MarketQuote(Base):
    """Quote snapshot stored with a signal or a trade (audit trail of the price a decision was based on)."""
    __tablename__ = "market_quotes"
    __table_args__ = (Index("ix_market_quotes_asset_ts", "broker", "asset_id", "ts"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    broker: Mapped[str] = mapped_column(String(16))
    asset_id: Mapped[int] = mapped_column(BigInteger)
    price: Mapped[Decimal] = mapped_column(PRICE)
    ts: Mapped[datetime] = _ts()
    source: Mapped[str] = mapped_column(String(32))                       # binodex-chart-1m | mock | ...


class BinoDexOrder(Base):
    """Journal of every Binodex trade request, written BEFORE the request is sent (Kairo, unchanged).
    sending -> confirmed | failed ; unknown blocks new trades of the user until reconciled."""
    __tablename__ = "binodex_orders"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    client_ref: Mapped[str] = mapped_column(String(36), unique=True)
    user_id: Mapped[int] = mapped_column(BigInteger, index=True)
    session_id: Mapped[int | None] = mapped_column(Integer, index=True)
    trade_no: Mapped[int | None] = mapped_column(Integer)
    step: Mapped[int | None] = mapped_column(Integer)
    asset_id: Mapped[int] = mapped_column(BigInteger)
    symbol: Mapped[str] = mapped_column(String(32))
    action: Mapped[str] = mapped_column(String(4))
    amount_cents: Mapped[int] = mapped_column(BigInteger)
    duration: Mapped[int] = mapped_column(Integer)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=True)
    status: Mapped[str] = mapped_column(String(12), default="sending", index=True)
    broker_trade_id: Mapped[int | None] = mapped_column(BigInteger, unique=True)
    open_price: Mapped[float | None] = mapped_column(Float)               # quote, not money (Kairo shape)
    open_ts: Mapped[float | None] = mapped_column(Float)
    expiry_ts: Mapped[float | None] = mapped_column(Float)
    payout: Mapped[int | None] = mapped_column(Integer)
    error: Mapped[str | None] = mapped_column(Text)
    sent_at: Mapped[datetime] = _ts(default=utcnow)
    updated_at: Mapped[datetime] = _ts(default=utcnow, onupdate=utcnow)


# ============================================================================ trading
class TradingSettings(Base):
    """The user's last auto-trade configuration (pre-fills the form; the session stores its own snapshot)."""
    __tablename__ = "trading_settings"

    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    account: Mapped[str] = mapped_column(String(8), default="demo")
    stake: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("1"))
    expiry_sec: Mapped[int] = mapped_column(Integer, default=60)
    max_trades: Mapped[int] = mapped_column(Integer, default=10)
    max_session_loss: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("10"))
    max_daily_loss: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("20"))
    budget: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("20"))
    duration_sec: Mapped[int] = mapped_column(Integer, default=1800)
    assets: Mapped[list] = mapped_column(JSON, default=list)
    scanner: Mapped[bool] = mapped_column(Boolean, default=True)
    updated_at: Mapped[datetime] = _ts(default=utcnow, onupdate=utcnow)


class TradeSession(Base):
    """prepared -> running -> stopping -> finished | stopped | failed ; prepared -> expired"""
    __tablename__ = "trade_sessions"
    __table_args__ = (
        CheckConstraint("account in ('demo','real','mock')", name="ck_trade_sessions_account"),
        Index("ix_trade_sessions_user_status", "user_id", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"))
    market: Mapped[str] = mapped_column(String(16), default="options")
    account: Mapped[str] = mapped_column(String(8))
    broker_mode: Mapped[str] = mapped_column(String(16))                 # bdx_demo | bdx_real | mock
    status: Mapped[str] = mapped_column(String(16), default="prepared", index=True)
    config: Mapped[dict] = mapped_column(JSON, default=dict)             # frozen snapshot confirmed by the user
    stake: Mapped[Decimal] = mapped_column(MONEY)
    expiry_sec: Mapped[int] = mapped_column(Integer)
    max_trades: Mapped[int] = mapped_column(Integer)
    max_session_loss: Mapped[Decimal] = mapped_column(MONEY)
    budget: Mapped[Decimal] = mapped_column(MONEY)
    duration_sec: Mapped[int] = mapped_column(Integer)
    trades_done: Mapped[int] = mapped_column(Integer, default=0)
    wins: Mapped[int] = mapped_column(Integer, default=0)
    losses: Mapped[int] = mapped_column(Integer, default=0)
    refunds: Mapped[int] = mapped_column(Integer, default=0)
    pnl: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0"))
    stop_reason: Mapped[str | None] = mapped_column(String(48))
    events: Mapped[list] = mapped_column(JSON, default=list)
    tokens_charged: Mapped[int] = mapped_column(Integer, default=0)
    idempotency_key: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = _ts(default=utcnow)
    started_at: Mapped[datetime | None] = _ts()
    ends_at: Mapped[datetime | None] = _ts()
    finished_at: Mapped[datetime | None] = _ts()
    last_trade_at: Mapped[datetime | None] = _ts()
    notified: Mapped[bool] = mapped_column(Boolean, default=False)


class TradeOrder(Base):
    """Engine-level order (one per trade attempt). client_order_id is the idempotency key end to end.
    pending -> sent -> confirmed | failed | unknown"""
    __tablename__ = "trade_orders"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    client_order_id: Mapped[str] = mapped_column(String(64), unique=True)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), index=True)
    session_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("trade_sessions.id"), index=True)
    signal_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("signals.id"))
    account: Mapped[str] = mapped_column(String(8))
    broker_mode: Mapped[str] = mapped_column(String(16))
    asset_id: Mapped[int] = mapped_column(BigInteger)
    symbol: Mapped[str] = mapped_column(String(32))
    is_otc: Mapped[bool] = mapped_column(Boolean, default=True)
    trade_no: Mapped[int | None] = mapped_column(Integer)
    managed_by: Mapped[int | None] = mapped_column(BigInteger)          # admin who placed it (managed trading)
    direction: Mapped[str] = mapped_column(String(4))                    # up | down
    stake: Mapped[Decimal] = mapped_column(MONEY)
    expiry_sec: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(12), default="pending", index=True)
    broker_ref: Mapped[str | None] = mapped_column(String(64))
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _ts(default=utcnow)
    updated_at: Mapped[datetime] = _ts(default=utcnow, onupdate=utcnow)


class Trade(Base):
    """A trade confirmed by the broker. Statistics use only rows with a final result."""
    __tablename__ = "trades"
    __table_args__ = (
        UniqueConstraint("broker_mode", "broker_ref", name="uq_trades_broker_ref"),
        Index("ix_trades_user_account_opened", "user_id", "account", "opened_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    order_id: Mapped[int] = mapped_column(Integer, ForeignKey("trade_orders.id"), unique=True)
    session_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("trade_sessions.id"), index=True)
    signal_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("signals.id"))
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"))
    account: Mapped[str] = mapped_column(String(8))
    broker_mode: Mapped[str] = mapped_column(String(16))
    source: Mapped[str] = mapped_column(String(8))                       # auto | signal | managed
    asset_id: Mapped[int] = mapped_column(BigInteger)
    symbol: Mapped[str] = mapped_column(String(32))
    is_otc: Mapped[bool] = mapped_column(Boolean, default=True)
    direction: Mapped[str] = mapped_column(String(4))
    stake: Mapped[Decimal] = mapped_column(MONEY)
    payout: Mapped[int] = mapped_column(Integer)
    open_price: Mapped[Decimal | None] = mapped_column(PRICE)
    close_price: Mapped[Decimal | None] = mapped_column(PRICE)
    opened_at: Mapped[datetime] = _ts()
    expires_at: Mapped[datetime] = _ts()
    closed_at: Mapped[datetime | None] = _ts()
    result: Mapped[str] = mapped_column(String(8), default="pending", index=True)   # pending|win|loss|refund
    pnl: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0"))
    broker_ref: Mapped[str] = mapped_column(String(64))


class Signal(Base):
    """ACTIVE -> ACCEPTED -> EXECUTED | ACTIVE -> REJECTED | EXPIRED | CANCELLED"""
    __tablename__ = "signals"
    __table_args__ = (Index("ix_signals_user_created", "user_id", "created_at"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    market: Mapped[str] = mapped_column(String(16))                      # options | futures | forex
    user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"))
    broker: Mapped[str] = mapped_column(String(16))
    asset_id: Mapped[int] = mapped_column(BigInteger)
    symbol: Mapped[str] = mapped_column(String(32))
    is_otc: Mapped[bool] = mapped_column(Boolean, default=False)
    direction: Mapped[str] = mapped_column(String(8))                    # up | down (options), long | short
    timeframe: Mapped[str] = mapped_column(String(8))
    expiry_sec: Mapped[int | None] = mapped_column(Integer)
    price: Mapped[Decimal] = mapped_column(PRICE)
    payout: Mapped[int | None] = mapped_column(Integer)                  # only when the catalog confirmed it
    entry: Mapped[Decimal | None] = mapped_column(PRICE)
    stop_loss: Mapped[Decimal | None] = mapped_column(PRICE)
    take_profit: Mapped[Decimal | None] = mapped_column(PRICE)
    risk: Mapped[str] = mapped_column(String(8))                          # LOW | MEDIUM | HIGH
    analysis: Mapped[dict] = mapped_column(JSON, default=dict)
    basis: Mapped[str] = mapped_column(Text)
    cancel_conditions: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(12), default="ACTIVE", index=True)
    quote_ts: Mapped[datetime] = _ts()
    created_at: Mapped[datetime] = _ts(default=utcnow)
    expires_at: Mapped[datetime] = _ts()
    decided_at: Mapped[datetime | None] = _ts()
    tokens_charged: Mapped[int] = mapped_column(Integer, default=0)


class SignalHistory(Base):
    __tablename__ = "signal_history"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    signal_id: Mapped[str] = mapped_column(String(36), ForeignKey("signals.id", ondelete="CASCADE"), index=True)
    status: Mapped[str] = mapped_column(String(12))
    note: Mapped[str | None] = mapped_column(Text)
    at: Mapped[datetime] = _ts(default=utcnow)


# ============================================================================ tokens & referrals
class TokenBalance(Base):
    __tablename__ = "token_balances"
    __table_args__ = (CheckConstraint("balance >= 0", name="ck_token_balance_non_negative"),)

    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    balance: Mapped[int] = mapped_column(BigInteger, default=0)
    updated_at: Mapped[datetime] = _ts(default=utcnow, onupdate=utcnow)


class TokenLedger(Base):
    """Every balance change. idempotency_key makes each business event count once."""
    __tablename__ = "token_ledger"
    __table_args__ = (Index("ix_token_ledger_user_created", "user_id", "created_at"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"))
    delta: Mapped[int] = mapped_column(BigInteger)
    balance_after: Mapped[int] = mapped_column(BigInteger)
    kind: Mapped[str] = mapped_column(String(24))      # welcome|referral|admin_credit|admin_debit|promo|deposit|spend|refund
    reason: Mapped[str | None] = mapped_column(Text)
    idempotency_key: Mapped[str] = mapped_column(String(128), unique=True)
    ref_type: Mapped[str | None] = mapped_column(String(24))
    ref_id: Mapped[str | None] = mapped_column(String(64))
    actor_id: Mapped[int | None] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = _ts(default=utcnow)


class Referral(Base):
    __tablename__ = "referrals"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    referrer_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), index=True)
    referred_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), unique=True)
    status: Mapped[str] = mapped_column(String(16), default="registered")   # registered | qualified | rewarded
    created_at: Mapped[datetime] = _ts(default=utcnow)


class ReferralReward(Base):
    __tablename__ = "referral_rewards"
    __table_args__ = (UniqueConstraint("referral_id", "event", name="uq_referral_reward_event"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    referral_id: Mapped[int] = mapped_column(Integer, ForeignKey("referrals.id", ondelete="CASCADE"))
    referrer_id: Mapped[int] = mapped_column(BigInteger, index=True)
    event: Mapped[str] = mapped_column(String(32))                         # e.g. broker_linked
    amount: Mapped[int] = mapped_column(Integer)
    ledger_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("token_ledger.id"))
    created_at: Mapped[datetime] = _ts(default=utcnow)


class DepositEvent(Base):
    """A Binodex deposit confirmed server-side (GET /broker/user/payments/:id). One bonus per payment."""
    __tablename__ = "deposit_events"
    __table_args__ = (UniqueConstraint("broker", "payment_id", name="uq_deposit_payment"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), index=True)
    broker: Mapped[str] = mapped_column(String(16), default="binodex")
    payment_id: Mapped[int] = mapped_column(BigInteger)
    amount: Mapped[Decimal | None] = mapped_column(MONEY)
    status: Mapped[str] = mapped_column(String(16))
    tokens: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = _ts(default=utcnow)


# ============================================================================ education
class EducationCategory(Base):
    __tablename__ = "education_categories"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(String(128))
    sort: Mapped[int] = mapped_column(Integer, default=100)
    is_published: Mapped[bool] = mapped_column(Boolean, default=False)
    deleted_at: Mapped[datetime | None] = _ts()


class Course(Base):
    __tablename__ = "courses"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    category_id: Mapped[int] = mapped_column(Integer, ForeignKey("education_categories.id"), index=True)
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    cover_url: Mapped[str | None] = mapped_column(Text)
    sort: Mapped[int] = mapped_column(Integer, default=100)
    token_cost: Mapped[int] = mapped_column(Integer, default=0)
    is_published: Mapped[bool] = mapped_column(Boolean, default=False)
    deleted_at: Mapped[datetime | None] = _ts()
    created_at: Mapped[datetime] = _ts(default=utcnow)


class Lesson(Base):
    __tablename__ = "lessons"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    course_id: Mapped[int] = mapped_column(Integer, ForeignKey("courses.id"), index=True)
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text, default="")                   # markdown, rendered safely on the client
    youtube_id: Mapped[str | None] = mapped_column(String(16))           # embed only, never downloaded
    video_url: Mapped[str | None] = mapped_column(Text)
    images: Mapped[list] = mapped_column(JSON, default=list)
    sort: Mapped[int] = mapped_column(Integer, default=100)
    is_published: Mapped[bool] = mapped_column(Boolean, default=False)
    deleted_at: Mapped[datetime | None] = _ts()
    updated_at: Mapped[datetime] = _ts(default=utcnow, onupdate=utcnow)


class UserLessonProgress(Base):
    __tablename__ = "user_lesson_progress"

    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    lesson_id: Mapped[int] = mapped_column(Integer, ForeignKey("lessons.id", ondelete="CASCADE"), primary_key=True)
    completed_at: Mapped[datetime | None] = _ts()
    last_opened_at: Mapped[datetime] = _ts(default=utcnow)


class CourseAccess(Base):
    __tablename__ = "course_access"

    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    course_id: Mapped[int] = mapped_column(Integer, ForeignKey("courses.id", ondelete="CASCADE"), primary_key=True)
    granted_at: Mapped[datetime] = _ts(default=utcnow)


# ============================================================================ activity, notifications, admin
class ActivityEvent(Base):
    """Feed for the ticker. Text is already anonymised; user_id is kept for moderation and never exposed."""
    __tablename__ = "activity_events"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    kind: Mapped[str] = mapped_column(String(32))
    text: Mapped[str] = mapped_column(String(200))
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)
    user_id: Mapped[int | None] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = _ts(default=utcnow, index=True)


class Notification(Base):
    __tablename__ = "notifications"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(32))
    text: Mapped[str] = mapped_column(Text)
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    dedupe_key: Mapped[str] = mapped_column(String(128), unique=True)
    status: Mapped[str] = mapped_column(String(12), default="queued", index=True)   # queued | sent | failed
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = _ts(default=utcnow)
    sent_at: Mapped[datetime | None] = _ts()


class AdminAuditLog(Base):
    __tablename__ = "admin_audit_log"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    actor_id: Mapped[int] = mapped_column(BigInteger, index=True)
    actor_role: Mapped[str] = mapped_column(String(16))
    action: Mapped[str] = mapped_column(String(48))
    target_type: Mapped[str | None] = mapped_column(String(32))
    target_id: Mapped[str | None] = mapped_column(String(64))
    before: Mapped[dict | None] = mapped_column(JSON)
    after: Mapped[dict | None] = mapped_column(JSON)
    reason: Mapped[str | None] = mapped_column(Text)
    via: Mapped[str] = mapped_column(String(8), default="web")              # web | bot
    created_at: Mapped[datetime] = _ts(default=utcnow, index=True)


class SystemSetting(Base):
    __tablename__ = "system_settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[dict] = mapped_column(JSON)                              # {"v": ...}
    updated_at: Mapped[datetime] = _ts(default=utcnow, onupdate=utcnow)
    updated_by: Mapped[int | None] = mapped_column(BigInteger)


class IdempotencyRecord(Base):
    __tablename__ = "idempotency_records"

    key: Mapped[str] = mapped_column(String(128), primary_key=True)        # "<user>:<scope>:<client key>"
    user_id: Mapped[int] = mapped_column(BigInteger, index=True)
    scope: Mapped[str] = mapped_column(String(32))
    request_hash: Mapped[str] = mapped_column(String(64))
    status_code: Mapped[int | None] = mapped_column(Integer)
    response: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = _ts(default=utcnow, index=True)


class ManagedConsent(Base):
    """The user's permission for an experienced trader (admin) to open trades on their Binodex account.
    Off by default; separate for demo and real; every trade is capped by max_stake; revocable at any time."""
    __tablename__ = "managed_consents"
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    demo: Mapped[bool] = mapped_column(Boolean, default=False)
    real: Mapped[bool] = mapped_column(Boolean, default=False)
    max_stake: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("5"))
    updated_at: Mapped[datetime] = _ts(default=utcnow, onupdate=utcnow)
