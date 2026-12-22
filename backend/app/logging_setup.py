"""Structured logging with secret redaction."""
from __future__ import annotations

import json
import logging
import re
import sys
from datetime import UTC, datetime

# Patterns that look like secrets. Base58 private keys are ~87-88 chars; we redact any
# base58 run >= 80 chars (public keys/mints are 32-44 chars and signatures ~88 — signatures
# are public, but redacting them in *log text* is harmless; they are stored in the DB).
_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\b[1-9A-HJ-NP-Za-km-z]{80,}\b"), "[REDACTED_B58]"),
    (re.compile(r"\[\s*(?:\d{1,3}\s*,\s*){63}\d{1,3}\s*\]"), "[REDACTED_KEYPAIR]"),
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-]+"), r"\1[REDACTED]"),
    (re.compile(r"(?i)((?:api[_-]?key|api[_-]?hash|secret|password|private[_-]?key)\s*[=:]\s*)\S+"), r"\1[REDACTED]"),
    (re.compile(r"sk-ant-[A-Za-z0-9_\-]+"), "[REDACTED_ANTHROPIC_KEY]"),
]


def redact(text: str) -> str:
    for pat, repl in _PATTERNS:
        text = pat.sub(repl, text)
    return text


class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
        except Exception:  # pragma: no cover
            return True
        record.msg = redact(msg)
        record.args = ()
        return True


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        if record.exc_info:
            payload["exc"] = redact(self.formatException(record.exc_info))
        return json.dumps(payload)


def configure_logging(level: str = "INFO", as_json: bool = True) -> None:
    root = logging.getLogger()
    root.setLevel(level)
    for h in list(root.handlers):
        root.removeHandler(h)
    handler = logging.StreamHandler(sys.stdout)
    handler.addFilter(RedactingFilter())
    handler.setFormatter(JsonFormatter() if as_json else logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root.addHandler(handler)
    # quiet noisy libs
    for noisy in ("httpx", "httpcore", "aiosqlite", "sqlalchemy.engine", "telethon"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
