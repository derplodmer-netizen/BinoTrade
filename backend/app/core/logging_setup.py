"""Structured logging to stdout (Railway collects it). A filter masks anything that looks like a secret,
as a second line of defence: the code itself never logs tokens, initData, e-mail codes or request bodies."""
from __future__ import annotations

import json
import logging
import re
import sys
import time

SECRET_PATTERNS = [
    re.compile(r"(Bearer\s+)[A-Za-z0-9._\-]+", re.I),
    re.compile(r"((?:access|refresh)_token[\"'=:\s]+)[^\s\"',}]+", re.I),
    re.compile(r"(client_secret[\"'=:\s]+)[^\s\"',}]+", re.I),
    re.compile(r"(hash=)[0-9a-f]{64}", re.I),
    re.compile(r"(\d{6,12}:)[A-Za-z0-9_-]{30,}"),                 # Telegram bot token
    re.compile(r"([?&](?:key|token)=)[^&\s]+", re.I),               # snapshot / partner URLs
]


def redact(text: str) -> str:
    for p in SECRET_PATTERNS:
        text = p.sub(r"\1***", text)
    return text


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        msg = redact(record.getMessage())
        out = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(record.created)) + "Z", "level": record.levelname,
               "logger": record.name, "msg": msg}
        if record.exc_info:
            out["exc"] = redact(self.formatException(record.exc_info))
        return json.dumps(out, ensure_ascii=False)


def setup_logging(level: str = "INFO") -> None:
    h = logging.StreamHandler(sys.stdout)
    h.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [h]
    root.setLevel(level.upper())
    for noisy in ("httpx", "httpcore", "aiogram.event", "uvicorn.access"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
