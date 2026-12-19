"""When the bot should delete a message it sent itself."""

from __future__ import annotations

from collections.abc import Collection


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
