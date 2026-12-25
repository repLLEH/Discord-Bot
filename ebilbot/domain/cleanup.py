"""Cleanup policy for command invocations and bot replies."""

from __future__ import annotations

from collections.abc import Collection

SWEEP_MINUTES = 30


def looks_like_command(content: str, prefix: str) -> bool:
    """True for a user message that starts with the command prefix."""

    return bool(prefix) and content.startswith(prefix)


def cleanup_status(enabled: bool, seconds: int) -> str:
    if not enabled:
        return "Очистка выключена."
    return f"Очистка включена: команды раз в {SWEEP_MINUTES} мин., ответы бота через {seconds} с."


def should_cleanup_bot_message(
    *,
    enabled: bool,
    channel_id: int,
    protected_channel_ids: Collection[int],
    has_components: bool,
) -> bool:
    """Ordinary channel replies are removed. Panels, the journal, and system posts stay."""

    if not enabled or has_components:
        return False
    return channel_id not in protected_channel_ids
