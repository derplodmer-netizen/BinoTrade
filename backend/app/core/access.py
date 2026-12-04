"""Access to BinoTrade: only for users whose Binodex account is registered through the partner's referral link.

Pure decision function (tested without a database). "Registered through the link" is decided by Binodex:
  * `is_partner_client` from the login / OAuth response (a new e-mail registered by our e-mail-code login with
    BINODEX_PARTNER_CODE is attributed to the partner too), or
  * the Partner API: GET /partner-api/stats/trader/{id} answers 404 for a trader who is not ours.
The user cannot claim it; nothing from the client is trusted.

Exempt: OWNER / ADMIN / SUPPORT (they must be able to manage the system), MOCK_MODE (no broker exists) and the
operator's let-in lists: ACCESS_ALLOW_TG_IDS (no Binodex link needed) and ACCESS_ALLOW_BINODEX_IDS (a linked
account that counts as referred).
"""
from __future__ import annotations

from dataclasses import dataclass

REASONS = {
    "ok": "",
    "not_linked": "Зарегистрируйся в Binodex по ссылке BinoTrade и подключи аккаунт, чтобы открыть доступ.",
    "not_partner": "Этот аккаунт Binodex зарегистрирован не по ссылке BinoTrade. Создай новый аккаунт по ссылке "
                   "и подключи его, либо обратись в поддержку.",
}


@dataclass(frozen=True)
class Access:
    granted: bool
    reason: str               # ok | not_linked | not_partner

    @property
    def message(self) -> str:
        return REASONS[self.reason]


def decide(*, required: bool, mock_mode: bool, role: str, linked: bool, is_partner_client: bool | None,
           allowed_user: bool = False, allowed_account: bool = False) -> Access:
    if not required or mock_mode or role in ("OWNER", "ADMIN", "SUPPORT") or allowed_user:
        return Access(True, "ok")
    if not linked:
        return Access(False, "not_linked")
    if is_partner_client is not True and not allowed_account:
        return Access(False, "not_partner")
    return Access(True, "ok")
