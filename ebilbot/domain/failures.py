"""User-facing reason for a failed command, without secrets or raw URLs."""

from __future__ import annotations

import re

_URL = re.compile(r"https?://\S+", re.IGNORECASE)
_SECRET = re.compile(
    r"(?i)(token|authorization|api[_-]?key|cookie|password|secret)\s*[:=]\s*\S+"
)
_MAX_REASON = 180


def public_failure_reason(exc: BaseException) -> str:
    """Short reason safe to show in Discord. Empty detail falls back to the type."""

    kind = type(exc).__name__
    detail = " ".join(str(exc).split())
    detail = _URL.sub("[ссылка]", detail)
    detail = _SECRET.sub(r"\1=[скрыто]", detail)
    if len(detail) > _MAX_REASON:
        detail = detail[: _MAX_REASON - 1] + "…"
    if not detail or detail == kind:
        return kind
    return f"{kind}: {detail}"


def command_failure_text(exc: BaseException) -> str:
    return f"Произошла ошибка при выполнении команды: {public_failure_reason(exc)}"
