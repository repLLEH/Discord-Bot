"""Catch command failures so one bad callback cannot stop the process.

Every ``Feature`` command is wrapped when the cog is created. The wrapper logs
the exception type and traceback, then replies with the sanitized reason.
A failed reply is logged and swallowed: Discord errors must not escape the handler.
``CommandError`` still propagates so missing arguments and permission checks
reach ``EbilBot.on_command_error``.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from functools import wraps
from typing import Any

import discord
from discord.ext import commands

from ebilbot.domain.failures import command_failure_text
from ebilbot.phrases import ERROR

logger = logging.getLogger(__name__)

_GUARDED = "_ebil_guarded"


def log_failure(scope: str, exc: BaseException) -> None:
    """Log an exception type and traceback. The message line omits ``str(exc)``.

    HTTP libraries put request URLs in exception text, and those URLs can carry
    API keys. The traceback is still attached for the journal.
    """

    logger.error("%s failed: %s", scope, type(exc).__name__, exc_info=exc)


async def safe_reply(
    ctx: Any,
    text: str,
    *,
    command_name: str | None = None,
    redirect: bool = True,
) -> None:
    """Reply to the user. A send failure is logged and does not propagate.

    ``redirect=False`` keeps the text as a reply to the command even when a
    system channel is configured.
    """

    label = command_name or _command_label(ctx)
    try:
        if redirect and await _send_system_notice(ctx, text):
            return
        await reply_or_send(ctx, text)
    except Exception as exc:
        logger.error("Command %s failed to reply: %s", label, type(exc).__name__)


def unknown_message(exc: BaseException) -> bool:
    """True when Discord says the referenced message is already gone."""

    return isinstance(exc, discord.NotFound) or getattr(exc, "code", None) == 10008


async def reply_or_send(ctx: Any, content: str | None = None, **kwargs: Any) -> Any:
    """Reply to the command. If that message is gone, send a new channel message."""

    try:
        if content is None:
            return await ctx.reply(**kwargs)
        return await ctx.reply(content, **kwargs)
    except Exception as exc:
        if not unknown_message(exc):
            raise
        send = getattr(ctx, "send", None)
        if not callable(send):
            raise
        if content is None:
            return await send(**kwargs)
        return await send(content, **kwargs)


async def safe_edit(message: Any, **kwargs: Any) -> Any:
    """Edit a progress message. If cleanup already removed it, send the text again."""

    try:
        return await message.edit(**kwargs)
    except Exception as exc:
        if not unknown_message(exc):
            raise
        send = getattr(getattr(message, "channel", None), "send", None)
        if not callable(send):
            send = getattr(message, "send", None)
        if not callable(send):
            raise
        content = kwargs.get("content")
        extra = {key: value for key, value in kwargs.items() if key != "content"}
        if content is None:
            return await send(**extra)
        return await send(content, **extra)


async def _send_system_notice(ctx: Any, text: str) -> bool:
    """Send an error to the guild system channel when one is configured."""

    guild = getattr(ctx, "guild", None)
    guild_id = getattr(guild, "id", None)
    bot = getattr(ctx, "bot", None)
    services = getattr(bot, "services", None)
    store = getattr(services, "store", None)
    if not isinstance(guild_id, int) or store is None:
        return False
    channel_id = store.system_channel(guild_id)
    origin = getattr(getattr(ctx, "channel", None), "id", None)
    if channel_id is None or origin == channel_id:
        return False
    getter = getattr(guild, "get_channel", None)
    destination = getter(channel_id) if callable(getter) else None
    send = getattr(destination, "send", None)
    if not callable(send):
        return False
    try:
        await send(text)
    except Exception as exc:
        logger.error("System channel %s failed to receive a notice: %s", channel_id, type(exc).__name__)
        return False
    await reply_or_send(ctx, f"Подробности в <#{channel_id}>.")
    return True


def install_command_guards(feature: Any) -> None:
    """Wrap this cog's prefix commands, including group subcommands."""

    seen: set[int] = set()
    for command in getattr(feature, "__cog_commands__", ()):
        for item in _with_children(command):
            marker = id(item)
            if marker in seen:
                continue
            seen.add(marker)
            _guard_command(item)


def is_guarded(command: commands.Command[Any, ..., Any]) -> bool:
    return bool(getattr(command.callback, _GUARDED, False))


def _guard_command(command: commands.Command[Any, ..., Any]) -> None:
    callback = command.callback
    if getattr(callback, _GUARDED, False):
        return
    qualified_name = command.qualified_name

    @wraps(callback)
    async def guarded(*args: Any, **kwargs: Any) -> Any:
        try:
            return await callback(*args, **kwargs)
        except commands.CommandError:
            raise
        except Exception as exc:
            log_failure(f"Command {qualified_name}", exc)
            ctx = _find_context(args)
            if ctx is not None:
                await safe_reply(ctx, command_failure_text(exc), command_name=qualified_name)
            return None

    setattr(guarded, _GUARDED, True)
    command.callback = guarded


def _with_children(command: commands.Command[Any, ..., Any]) -> list[commands.Command[Any, ..., Any]]:
    found = [command]
    children = getattr(command, "commands", None)
    if not children:
        return found
    for child in children:
        found.extend(_with_children(child))
    return found


def _find_context(args: tuple[Any, ...]) -> Any:
    for item in args[:3]:
        if callable(getattr(item, "reply", None)):
            return item
    return None


def _command_label(ctx: Any) -> str:
    command = getattr(ctx, "command", None)
    qualified = getattr(command, "qualified_name", None)
    if isinstance(qualified, str) and qualified:
        return qualified
    return "unknown"


def guard_interaction(
    method: Callable[..., Awaitable[None]],
) -> Callable[..., Awaitable[None]]:
    """Log a panel or modal failure and answer the interaction instead of raising."""

    async def guarded(self: Any, interaction: Any, *args: Any, **kwargs: Any) -> None:
        try:
            await method(self, interaction, *args, **kwargs)
        except Exception as exc:
            guild_id = getattr(interaction, "guild_id", None)
            log_failure(f"Settings panel action guild={guild_id}", exc)
            await _reply_interaction(interaction, command_failure_text(exc))

    setattr(guarded, _GUARDED, True)
    return guarded


async def _reply_interaction(interaction: Any, text: str = ERROR) -> None:
    try:
        response = interaction.response
        if response.is_done():
            await interaction.followup.send(text, ephemeral=True)
            return
        await response.send_message(text, ephemeral=True)
    except Exception as exc:
        logger.error("Settings panel failed to reply: %s", type(exc).__name__)
