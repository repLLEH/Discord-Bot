"""Who may run a prefix command in a channel."""

from __future__ import annotations

from ebilbot.store import StateStore

CHANNEL_COMMAND = "канал"


def command_allowed(
    store: StateStore,
    *,
    guild_id: int | None,
    channel_id: int | None,
    command_root: str | None,
    is_administrator: bool,
) -> bool:
    """Empty allowlists permit every channel.

    Administrators can always run ``!канал`` so a restrictive list cannot
    lock them out of ``!канал сброс``.
    """
    if guild_id is None or channel_id is None:
        return True
    if is_administrator and command_root == CHANNEL_COMMAND:
        return True
    return store.allows(guild_id, channel_id)
