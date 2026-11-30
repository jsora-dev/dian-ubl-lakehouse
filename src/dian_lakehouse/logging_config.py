"""Structured logging configuration with defensive secret redaction."""

import logging
import re
import sys
from collections.abc import Sequence
from datetime import UTC, datetime

REDACTED_MARKER = "[REDACTED]"

_HEADER_REDACTION_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(r"(?i)(x-app-token[\"']?\s*[:=]\s*[\"']?)([^\s,;\"'}\])&]+)"),
        rf"\1{REDACTED_MARKER}",
    ),
    (
        re.compile(r"(?i)(socrata_app_token[\"']?\s*[:=]\s*[\"']?)([^\s,;\"'}\])&]+)"),
        rf"\1{REDACTED_MARKER}",
    ),
)


def _normalize_secrets(secrets_to_redact: Sequence[str]) -> tuple[str, ...]:
    """Normalize, deduplicate, and sort secrets longest-first for safe replacement."""
    unique = {item.strip() for item in secrets_to_redact if item and item.strip()}
    return tuple(sorted(unique, key=len, reverse=True))


def redact_sensitive_text(text: str, secrets_to_redact: Sequence[str] = ()) -> str:
    """Scrub configured secret strings and known token header patterns from text."""
    sanitized = text
    for secret in _normalize_secrets(secrets_to_redact):
        sanitized = sanitized.replace(secret, REDACTED_MARKER)
    for pattern, replacement in _HEADER_REDACTION_PATTERNS:
        sanitized = pattern.sub(replacement, sanitized)
    return sanitized


class SecretRedactingFilter(logging.Filter):
    """Logging filter that redacts tokens after message interpolation."""

    def __init__(self, secrets_to_redact: Sequence[str] = ()) -> None:
        super().__init__()
        self._secrets: tuple[str, ...] = _normalize_secrets(secrets_to_redact)

    def filter(self, record: logging.LogRecord) -> bool:
        rendered_message = record.getMessage()
        record.msg = redact_sensitive_text(rendered_message, self._secrets)
        record.args = ()
        if record.exc_info and not record.exc_text:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
        if record.exc_text:
            record.exc_text = redact_sensitive_text(record.exc_text, self._secrets)
        if record.stack_info:
            record.stack_info = redact_sensitive_text(record.stack_info, self._secrets)
        return True


class StructuredLogFormatter(logging.Formatter):
    """Deterministic UTC ISO-8601 single-line log formatter."""

    def __init__(self, secrets_to_redact: Sequence[str] = ()) -> None:
        super().__init__()
        self._secrets: tuple[str, ...] = _normalize_secrets(secrets_to_redact)

    def format(self, record: logging.LogRecord) -> str:
        timestamp = datetime.fromtimestamp(record.created, tz=UTC).isoformat(timespec="seconds")
        message = record.getMessage()
        formatted = f"{timestamp} | {record.levelname:<7} | {record.name} | {message}"
        if record.exc_info and not record.exc_text:
            record.exc_text = redact_sensitive_text(
                self.formatException(record.exc_info),
                self._secrets,
            )
        if record.exc_text:
            formatted = f"{formatted}\n{record.exc_text}"
        if record.stack_info:
            formatted = f"{formatted}\n{self.formatStack(record.stack_info)}"
        return redact_sensitive_text(formatted, self._secrets)


def configure_logging(
    level: str = "INFO",
    secrets_to_redact: Sequence[str] = (),
) -> logging.Logger:
    """Configure package structured logging and attach defensive secret redaction."""
    resolved_level = getattr(logging, level.strip().upper(), logging.INFO)
    redacting_filter = SecretRedactingFilter(secrets_to_redact=secrets_to_redact)

    pkg_logger = logging.getLogger("dian_lakehouse")
    pkg_logger.setLevel(resolved_level)
    pkg_logger.propagate = True

    stream_handler: logging.Handler | None = None
    for handler in pkg_logger.handlers:
        if getattr(handler, "_dian_lakehouse_managed", False):
            stream_handler = handler
            break

    if stream_handler is None:
        stream_handler = logging.StreamHandler(stream=sys.stderr)
        stream_handler._dian_lakehouse_managed = True  # type: ignore[attr-defined]
        pkg_logger.addHandler(stream_handler)

    stream_handler.setFormatter(StructuredLogFormatter(secrets_to_redact=secrets_to_redact))
    stream_handler.setLevel(resolved_level)
    stream_handler.filters = [
        f for f in stream_handler.filters if not isinstance(f, SecretRedactingFilter)
    ]
    stream_handler.addFilter(redacting_filter)

    root_logger = logging.getLogger()
    for root_handler in root_logger.handlers:
        root_handler.filters = [
            f for f in root_handler.filters if not isinstance(f, SecretRedactingFilter)
        ]
        root_handler.addFilter(redacting_filter)

    return pkg_logger
