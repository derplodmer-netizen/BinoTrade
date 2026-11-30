"""initial BinoTrade schema

Revision ID: 0001
Revises:
Create Date: 2026-11-30
"""
from alembic import op
import sqlalchemy as sa

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

TS = sa.DateTime(timezone=True)
MONEY = sa.Numeric(18, 2)
PRICE = sa.Numeric(24, 8)


def ts(name, nullable=True, index=False):
    return sa.Column(name, TS, nullable=nullable, index=index)


def fk_user(name="user_id", primary=False, nullable=False, ondelete="CASCADE", index=False):
    return sa.Column(name, sa.BigInteger, sa.ForeignKey("users.id", ondelete=ondelete), primary_key=primary,
                     nullable=nullable, index=index)


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=False),
        sa.Column("username", sa.String(64), index=True),
        sa.Column("first_name", sa.String(128)),
        sa.Column("last_name", sa.String(128)),
        sa.Column("language", sa.String(8)),
        sa.Column("photo_url", sa.Text),
        sa.Column("ref_code", sa.String(16), nullable=False, unique=True),
        sa.Column("referrer_id", sa.BigInteger, sa.ForeignKey("users.id", ondelete="SET NULL"), index=True),
        sa.Column("is_blocked", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("block_reason", sa.Text),
        sa.Column("bot_blocked", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("kill_switch", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("settings", sa.JSON, nullable=False, server_default="{}"),
        ts("created_at", False, True),
        ts("last_seen_at"),
    )
    op.create_table(
        "user_roles",
        fk_user(primary=True),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column("granted_by", sa.BigInteger),
        ts("granted_at", False),
        sa.CheckConstraint("role in ('OWNER','ADMIN','SUPPORT')", name="ck_user_roles_role"),
    )
    op.create_table(
        "user_settings",
        fk_user(primary=True),
        sa.Column("notifications", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("signal_alerts", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("language", sa.String(8), nullable=False, server_default="ru"),
        ts("updated_at", False),
    )
    op.create_table(
        "broker_accounts",
        fk_user(primary=True),
        sa.Column("broker", sa.String(16), primary_key=True),
        sa.Column("external_user_id", sa.BigInteger, nullable=False),
        sa.Column("email", sa.String(255), nullable=False),
        sa.Column("access_token_enc", sa.Text, nullable=False),
        sa.Column("refresh_token_enc", sa.Text, nullable=False),
        ts("access_expires_at", False),
        sa.Column("profile", sa.JSON, nullable=False, server_default="{}"),
        sa.Column("status", sa.String(16), nullable=False, server_default="active"),
        sa.Column("link_method", sa.String(8), nullable=False, server_default="otp"),
        sa.Column("is_partner_client", sa.Boolean),
        sa.Column("real_total_cents", sa.BigInteger),
        sa.Column("demo_total_cents", sa.BigInteger),
        ts("balance_checked_at"),
        sa.Column("deposits_count", sa.Integer),
        ts("linked_at", False),
        ts("updated_at", False),
        sa.UniqueConstraint("broker", "external_user_id", name="uq_broker_external_user"),
    )
    op.create_table(
        "broker_sessions",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        fk_user(index=True),
        sa.Column("broker", sa.String(16), nullable=False, server_default="binodex"),
        sa.Column("method", sa.String(8), nullable=False),
        sa.Column("email_masked", sa.String(255)),
        sa.Column("state_hash", sa.String(64), unique=True),
        sa.Column("status", sa.String(16), nullable=False, server_default="started"),
        sa.Column("error", sa.String(64)),
        ts("created_at", False, True),
        ts("finished_at"),
    )
    op.create_table(
        "assets",
        sa.Column("broker", sa.String(16), primary_key=True),
        sa.Column("asset_id", sa.BigInteger, primary_key=True, autoincrement=False),
        sa.Column("symbol", sa.String(32), nullable=False, index=True),
        sa.Column("type", sa.String(32), nullable=False, server_default=""),
        sa.Column("market", sa.String(16), nullable=False, server_default="options"),
        sa.Column("is_otc", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("digits", sa.Integer, nullable=False, server_default="0"),
        sa.Column("payout", sa.Integer, nullable=False, server_default="0"),
        sa.Column("max_payout", sa.Integer, nullable=False, server_default="0"),
        sa.Column("min_timeframe", sa.Integer, nullable=False, server_default="0"),
        sa.Column("max_timeframe", sa.Integer, nullable=False, server_default="0"),
        sa.Column("scheduled_until", sa.BigInteger, nullable=False, server_default="0"),
        sa.Column("listed", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("enabled", sa.Boolean, nullable=False, server_default=sa.true()),
        ts("updated_at", False),
    )
    op.create_table(
        "market_quotes",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        sa.Column("broker", sa.String(16), nullable=False),
        sa.Column("asset_id", sa.BigInteger, nullable=False),
        sa.Column("price", PRICE, nullable=False),
        ts("ts", False),
        sa.Column("source", sa.String(32), nullable=False),
    )
    op.create_index("ix_market_quotes_asset_ts", "market_quotes", ["broker", "asset_id", "ts"])
    op.create_table(
        "binodex_orders",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("client_ref", sa.String(36), nullable=False, unique=True),
        sa.Column("user_id", sa.BigInteger, nullable=False, index=True),
        sa.Column("session_id", sa.Integer, index=True),
        sa.Column("trade_no", sa.Integer),
        sa.Column("step", sa.Integer),
        sa.Column("asset_id", sa.BigInteger, nullable=False),
        sa.Column("symbol", sa.String(32), nullable=False),
        sa.Column("action", sa.String(4), nullable=False),
        sa.Column("amount_cents", sa.BigInteger, nullable=False),
        sa.Column("duration", sa.Integer, nullable=False),
        sa.Column("is_demo", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("status", sa.String(12), nullable=False, server_default="sending", index=True),
        sa.Column("broker_trade_id", sa.BigInteger, unique=True),
        sa.Column("open_price", sa.Float),
        sa.Column("open_ts", sa.Float),
        sa.Column("expiry_ts", sa.Float),
        sa.Column("payout", sa.Integer),
        sa.Column("error", sa.Text),
        ts("sent_at", False),
        ts("updated_at", False),
    )
    op.create_table(
        "trading_settings",
        fk_user(primary=True),
        sa.Column("account", sa.String(8), nullable=False, server_default="demo"),
        sa.Column("stake", MONEY, nullable=False, server_default="1"),
        sa.Column("expiry_sec", sa.Integer, nullable=False, server_default="60"),
        sa.Column("max_trades", sa.Integer, nullable=False, server_default="10"),
        sa.Column("max_session_loss", MONEY, nullable=False, server_default="10"),
        sa.Column("max_daily_loss", MONEY, nullable=False, server_default="20"),
        sa.Column("budget", MONEY, nullable=False, server_default="20"),
        sa.Column("duration_sec", sa.Integer, nullable=False, server_default="1800"),
        sa.Column("assets", sa.JSON, nullable=False, server_default="[]"),
        sa.Column("scanner", sa.Boolean, nullable=False, server_default=sa.true()),
        ts("updated_at", False),
    )
    op.create_table(
        "trade_sessions",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        fk_user(),
        sa.Column("market", sa.String(16), nullable=False, server_default="options"),
        sa.Column("account", sa.String(8), nullable=False),
        sa.Column("broker_mode", sa.String(16), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="prepared", index=True),
        sa.Column("config", sa.JSON, nullable=False, server_default="{}"),
        sa.Column("stake", MONEY, nullable=False),
        sa.Column("expiry_sec", sa.Integer, nullable=False),
        sa.Column("max_trades", sa.Integer, nullable=False),
        sa.Column("max_session_loss", MONEY, nullable=False),
        sa.Column("budget", MONEY, nullable=False),
        sa.Column("duration_sec", sa.Integer, nullable=False),
        sa.Column("trades_done", sa.Integer, nullable=False, server_default="0"),
        sa.Column("wins", sa.Integer, nullable=False, server_default="0"),
        sa.Column("losses", sa.Integer, nullable=False, server_default="0"),
        sa.Column("refunds", sa.Integer, nullable=False, server_default="0"),
        sa.Column("pnl", MONEY, nullable=False, server_default="0"),
        sa.Column("stop_reason", sa.String(48)),
        sa.Column("events", sa.JSON, nullable=False, server_default="[]"),
        sa.Column("tokens_charged", sa.Integer, nullable=False, server_default="0"),
        sa.Column("idempotency_key", sa.String(64), nullable=False, unique=True),
        ts("created_at", False),
        ts("started_at"),
        ts("ends_at"),
        ts("finished_at"),
        ts("last_trade_at"),
        sa.Column("notified", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.CheckConstraint("account in ('demo','real','mock')", name="ck_trade_sessions_account"),
    )
    op.create_index("ix_trade_sessions_user_status", "trade_sessions", ["user_id", "status"])
    op.create_table(
        "signals",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("market", sa.String(16), nullable=False),
        fk_user(nullable=True),
        sa.Column("broker", sa.String(16), nullable=False),
        sa.Column("asset_id", sa.BigInteger, nullable=False),
        sa.Column("symbol", sa.String(32), nullable=False),
        sa.Column("is_otc", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("direction", sa.String(8), nullable=False),
        sa.Column("timeframe", sa.String(8), nullable=False),
        sa.Column("expiry_sec", sa.Integer),
        sa.Column("price", PRICE, nullable=False),
        sa.Column("payout", sa.Integer),
        sa.Column("entry", PRICE),
        sa.Column("stop_loss", PRICE),
        sa.Column("take_profit", PRICE),
        sa.Column("risk", sa.String(8), nullable=False),
        sa.Column("analysis", sa.JSON, nullable=False, server_default="{}"),
        sa.Column("basis", sa.Text, nullable=False),
        sa.Column("cancel_conditions", sa.Text),
        sa.Column("status", sa.String(12), nullable=False, server_default="ACTIVE", index=True),
        ts("quote_ts", False),
        ts("created_at", False),
        ts("expires_at", False),
        ts("decided_at"),
        sa.Column("tokens_charged", sa.Integer, nullable=False, server_default="0"),
    )
    op.create_index("ix_signals_user_created", "signals", ["user_id", "created_at"])
    op.create_table(
        "trade_orders",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("client_order_id", sa.String(64), nullable=False, unique=True),
        fk_user(index=True),
        sa.Column("session_id", sa.Integer, sa.ForeignKey("trade_sessions.id"), index=True),
        sa.Column("signal_id", sa.String(36), sa.ForeignKey("signals.id")),
        sa.Column("account", sa.String(8), nullable=False),
        sa.Column("broker_mode", sa.String(16), nullable=False),
        sa.Column("asset_id", sa.BigInteger, nullable=False),
        sa.Column("symbol", sa.String(32), nullable=False),
        sa.Column("is_otc", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("trade_no", sa.Integer),
        sa.Column("direction", sa.String(4), nullable=False),
        sa.Column("stake", MONEY, nullable=False),
        sa.Column("expiry_sec", sa.Integer, nullable=False),
        sa.Column("status", sa.String(12), nullable=False, server_default="pending", index=True),
        sa.Column("broker_ref", sa.String(64)),
        sa.Column("error", sa.Text),
        ts("created_at", False),
        ts("updated_at", False),
    )
    op.create_table(
        "trades",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("order_id", sa.Integer, sa.ForeignKey("trade_orders.id"), nullable=False, unique=True),
        sa.Column("session_id", sa.Integer, sa.ForeignKey("trade_sessions.id"), index=True),
        sa.Column("signal_id", sa.String(36), sa.ForeignKey("signals.id")),
        fk_user(),
        sa.Column("account", sa.String(8), nullable=False),
        sa.Column("broker_mode", sa.String(16), nullable=False),
        sa.Column("source", sa.String(8), nullable=False),
        sa.Column("asset_id", sa.BigInteger, nullable=False),
        sa.Column("symbol", sa.String(32), nullable=False),
        sa.Column("is_otc", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("direction", sa.String(4), nullable=False),
        sa.Column("stake", MONEY, nullable=False),
        sa.Column("payout", sa.Integer, nullable=False),
        sa.Column("open_price", PRICE),
        sa.Column("close_price", PRICE),
        ts("opened_at", False),
        ts("expires_at", False),
        ts("closed_at"),
        sa.Column("result", sa.String(8), nullable=False, server_default="pending", index=True),
        sa.Column("pnl", MONEY, nullable=False, server_default="0"),
        sa.Column("broker_ref", sa.String(64), nullable=False),
        sa.UniqueConstraint("broker_mode", "broker_ref", name="uq_trades_broker_ref"),
    )
    op.create_index("ix_trades_user_account_opened", "trades", ["user_id", "account", "opened_at"])
    op.create_table(
        "signal_history",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        sa.Column("signal_id", sa.String(36), sa.ForeignKey("signals.id", ondelete="CASCADE"), nullable=False,
                  index=True),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("note", sa.Text),
        ts("at", False),
    )
    op.create_table(
        "token_balances",
        fk_user(primary=True),
        sa.Column("balance", sa.BigInteger, nullable=False, server_default="0"),
        ts("updated_at", False),
        sa.CheckConstraint("balance >= 0", name="ck_token_balance_non_negative"),
    )
    op.create_table(
        "token_ledger",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        fk_user(),
        sa.Column("delta", sa.BigInteger, nullable=False),
        sa.Column("balance_after", sa.BigInteger, nullable=False),
        sa.Column("kind", sa.String(24), nullable=False),
        sa.Column("reason", sa.Text),
        sa.Column("idempotency_key", sa.String(128), nullable=False, unique=True),
        sa.Column("ref_type", sa.String(24)),
        sa.Column("ref_id", sa.String(64)),
        sa.Column("actor_id", sa.BigInteger),
        ts("created_at", False),
    )
    op.create_index("ix_token_ledger_user_created", "token_ledger", ["user_id", "created_at"])
    op.create_table(
        "referrals",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        fk_user("referrer_id", index=True),
        sa.Column("referred_id", sa.BigInteger, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False,
                  unique=True),
        sa.Column("status", sa.String(16), nullable=False, server_default="registered"),
        ts("created_at", False),
    )
    op.create_table(
        "referral_rewards",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("referral_id", sa.Integer, sa.ForeignKey("referrals.id", ondelete="CASCADE"), nullable=False),
        sa.Column("referrer_id", sa.BigInteger, nullable=False, index=True),
        sa.Column("event", sa.String(32), nullable=False),
        sa.Column("amount", sa.Integer, nullable=False),
        sa.Column("ledger_id", sa.BigInteger, sa.ForeignKey("token_ledger.id"), nullable=False),
        ts("created_at", False),
        sa.UniqueConstraint("referral_id", "event", name="uq_referral_reward_event"),
    )
    op.create_table(
        "deposit_events",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        fk_user(index=True),
        sa.Column("broker", sa.String(16), nullable=False, server_default="binodex"),
        sa.Column("payment_id", sa.BigInteger, nullable=False),
        sa.Column("amount", MONEY),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("tokens", sa.Integer, nullable=False, server_default="0"),
        ts("created_at", False),
        sa.UniqueConstraint("broker", "payment_id", name="uq_deposit_payment"),
    )
    op.create_table(
        "education_categories",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("title", sa.String(128), nullable=False),
        sa.Column("sort", sa.Integer, nullable=False, server_default="100"),
        sa.Column("is_published", sa.Boolean, nullable=False, server_default=sa.false()),
        ts("deleted_at"),
    )
    op.create_table(
        "courses",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("category_id", sa.Integer, sa.ForeignKey("education_categories.id"), nullable=False, index=True),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("description", sa.Text, nullable=False, server_default=""),
        sa.Column("cover_url", sa.Text),
        sa.Column("sort", sa.Integer, nullable=False, server_default="100"),
        sa.Column("token_cost", sa.Integer, nullable=False, server_default="0"),
        sa.Column("is_published", sa.Boolean, nullable=False, server_default=sa.false()),
        ts("deleted_at"),
        ts("created_at", False),
    )
    op.create_table(
        "lessons",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("course_id", sa.Integer, sa.ForeignKey("courses.id"), nullable=False, index=True),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("body", sa.Text, nullable=False, server_default=""),
        sa.Column("youtube_id", sa.String(16)),
        sa.Column("video_url", sa.Text),
        sa.Column("images", sa.JSON, nullable=False, server_default="[]"),
        sa.Column("sort", sa.Integer, nullable=False, server_default="100"),
        sa.Column("is_published", sa.Boolean, nullable=False, server_default=sa.false()),
        ts("deleted_at"),
        ts("updated_at", False),
    )
    op.create_table(
        "user_lesson_progress",
        fk_user(primary=True),
        sa.Column("lesson_id", sa.Integer, sa.ForeignKey("lessons.id", ondelete="CASCADE"), primary_key=True),
        ts("completed_at"),
        ts("last_opened_at", False),
    )
    op.create_table(
        "course_access",
        fk_user(primary=True),
        sa.Column("course_id", sa.Integer, sa.ForeignKey("courses.id", ondelete="CASCADE"), primary_key=True),
        ts("granted_at", False),
    )
    op.create_table(
        "activity_events",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("text", sa.String(200), nullable=False),
        sa.Column("is_demo", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("user_id", sa.BigInteger),
        ts("created_at", False, True),
    )
    op.create_table(
        "notifications",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        fk_user(index=True),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("text", sa.Text, nullable=False),
        sa.Column("payload", sa.JSON, nullable=False, server_default="{}"),
        sa.Column("dedupe_key", sa.String(128), nullable=False, unique=True),
        sa.Column("status", sa.String(12), nullable=False, server_default="queued", index=True),
        sa.Column("attempts", sa.Integer, nullable=False, server_default="0"),
        ts("created_at", False),
        ts("sent_at"),
    )
    op.create_table(
        "admin_audit_log",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        sa.Column("actor_id", sa.BigInteger, nullable=False, index=True),
        sa.Column("actor_role", sa.String(16), nullable=False),
        sa.Column("action", sa.String(48), nullable=False),
        sa.Column("target_type", sa.String(32)),
        sa.Column("target_id", sa.String(64)),
        sa.Column("before", sa.JSON),
        sa.Column("after", sa.JSON),
        sa.Column("reason", sa.Text),
        sa.Column("via", sa.String(8), nullable=False, server_default="web"),
        ts("created_at", False, True),
    )
    op.create_table(
        "system_settings",
        sa.Column("key", sa.String(64), primary_key=True),
        sa.Column("value", sa.JSON, nullable=False),
        ts("updated_at", False),
        sa.Column("updated_by", sa.BigInteger),
    )
    op.create_table(
        "idempotency_records",
        sa.Column("key", sa.String(128), primary_key=True),
        sa.Column("user_id", sa.BigInteger, nullable=False, index=True),
        sa.Column("scope", sa.String(32), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("status_code", sa.Integer),
        sa.Column("response", sa.JSON),
        ts("created_at", False, True),
    )


def downgrade() -> None:
    for t in ("idempotency_records", "system_settings", "admin_audit_log", "notifications", "activity_events",
              "course_access", "user_lesson_progress", "lessons", "courses", "education_categories",
              "deposit_events", "referral_rewards", "referrals", "token_ledger", "token_balances", "signal_history",
              "trades", "trade_orders", "signals", "trade_sessions", "trading_settings", "binodex_orders",
              "market_quotes", "assets", "broker_sessions", "broker_accounts", "user_settings", "user_roles", "users"):
        op.drop_table(t)
