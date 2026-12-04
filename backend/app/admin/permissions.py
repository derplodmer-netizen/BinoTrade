"""Roles and permissions, checked on the server for every admin route and bot command.

OWNER  — everything. Exactly one: OWNER_TELEGRAM_ID (env); cannot be granted or revoked from the panel.
ADMIN  — everything except managing roles, viewing env status details and changing owner-only settings.
SUPPORT— read users, their sessions and statistics; no changes to money-related state.
USER   — no admin access.

No permission lets anyone bypass risk management: admin settings can only make limits stricter than the
environment (see core/runtime_rules.py), and there is no "trade for user" action.
"""
from __future__ import annotations

ROLES = ("OWNER", "ADMIN", "SUPPORT", "USER")

PERMISSIONS = {
    "users.read": {"OWNER", "ADMIN", "SUPPORT"},
    "users.block": {"OWNER", "ADMIN"},
    "users.kill_switch": {"OWNER", "ADMIN"},
    "tokens.read": {"OWNER", "ADMIN", "SUPPORT"},
    "tokens.credit": {"OWNER", "ADMIN"},
    "tokens.debit": {"OWNER", "ADMIN"},
    "tokens.refund": {"OWNER", "ADMIN"},
    "trading.read": {"OWNER", "ADMIN", "SUPPORT"},
    "managed.trade": {"OWNER", "ADMIN"},       # open trades on accounts of users who allowed it
    "trading.settings": {"OWNER", "ADMIN"},
    "trading.kill_switch": {"OWNER", "ADMIN"},
    "trading.real_switch": {"OWNER"},
    "education.edit": {"OWNER", "ADMIN"},
    "system.read": {"OWNER", "ADMIN"},
    "system.env": {"OWNER"},
    "roles.manage": {"OWNER"},
    "audit.read": {"OWNER", "ADMIN"},
    "partner.read": {"OWNER", "ADMIN"},
    "support.positions": {"OWNER", "ADMIN", "SUPPORT"},
    "notifications.broadcast": {"OWNER", "ADMIN"},
}

# Settings whose change needs a higher permission than trading.settings
SETTING_PERMISSION = {
    "real_trading_enabled": "trading.real_switch",
    "global_kill_switch": "trading.kill_switch",
}


def resolve_role(user_id: int, owner_id: int, stored_role: str | None) -> str:
    if owner_id and user_id == owner_id:
        return "OWNER"
    if stored_role in ("ADMIN", "SUPPORT"):
        return stored_role
    return "USER"


def can(role: str, permission: str) -> bool:
    return role in PERMISSIONS.get(permission, set())


def setting_permission(key: str) -> str:
    return SETTING_PERMISSION.get(key, "trading.settings")


def grantable(actor_role: str, target_role: str) -> bool:
    return actor_role == "OWNER" and target_role in ("ADMIN", "SUPPORT", "USER")
