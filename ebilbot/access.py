"""Channel access and permissions that protect moderators from bot actions."""

from __future__ import annotations

import discord

from ebilbot.store import StateStore

CHANNEL_COMMAND = "канал"


def has_staff_permissions(perms: discord.Permissions) -> bool:
    return (
        perms.administrator or perms.manage_guild or perms.manage_roles
        or perms.moderate_members or perms.kick_members or perms.ban_members
        or perms.manage_messages or perms.manage_channels or perms.manage_threads
        or perms.manage_webhooks or perms.manage_nicknames or perms.view_audit_log
        or perms.mute_members or perms.deafen_members or perms.move_members
    )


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
