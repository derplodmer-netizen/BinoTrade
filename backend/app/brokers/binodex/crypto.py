"""Encryption of broker tokens at rest (Fernet: AES-128-CBC + HMAC-SHA256).

BINODEX_TOKEN_KEY holds one or more comma-separated Fernet keys. The first key
encrypts; every key decrypts, so keys can be rotated without logging users out:
put the new key first, keep the old one after it, re-save, then drop the old key.

Generate a key:  python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
"""
from __future__ import annotations

from cryptography.fernet import Fernet, InvalidToken, MultiFernet

from .errors import BinoDexNotConfigured, BinoDexRelinkRequired


class TokenCipher:
    def __init__(self, keys: str) -> None:
        parts = [k.strip() for k in (keys or "").split(",") if k.strip()]
        if not parts:
            raise BinoDexNotConfigured("BINODEX_TOKEN_KEY is empty")
        try:
            self._f = MultiFernet([Fernet(k.encode()) for k in parts])
        except (ValueError, TypeError) as exc:
            raise BinoDexNotConfigured("BINODEX_TOKEN_KEY is not a valid Fernet key") from exc

    def encrypt(self, value: str) -> str:
        return self._f.encrypt(value.encode()).decode()

    def decrypt(self, value: str) -> str:
        try:
            return self._f.decrypt(value.encode()).decode()
        except InvalidToken as exc:
            # Key was replaced without keeping the old one: tokens are unreadable.
            raise BinoDexRelinkRequired("Не удалось расшифровать токены BinoDex") from exc

    def rotate(self, value: str) -> str:
        return self._f.rotate(value.encode()).decode()
