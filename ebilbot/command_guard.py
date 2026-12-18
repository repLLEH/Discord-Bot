"""Catch command failures so one bad callback cannot stop the process.

Every ``Feature`` command is wrapped when the cog is created. The wrapper logs
the exception type and traceback, then replies with ``phrases.ERROR``. A failed
reply is logged and swallowed: Discord errors must not escape the handler.
``CommandError`` still propagates so missing arguments and permission checks
reach ``EbilBot.on_command_error``.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import Any

from discord.ext import commands

from ebilbot.phrases import ERROR

logger = logging.getLogger(__name__)

_GUARDED = "_ebil_guarded"


def log_failure(scope: str, exc: BaseException) -> None:
    """Log an exception type and traceback. The message line omits ``str(exc)``.

    HTTP libraries put request URLs in exception text, and those URLs can carry
    API keys. The traceback is still attached for the journal.
    """

    logger.error("%s failed: %s", scope, type(exc).__name__, exc_info=exc)


async def safe_reply(ctx: Any, text: str, *, command_name: str | None = None) -> None:
    """Reply to the user. A send failure is logged and does not propagate."""

    label = command_name or _command_label(ctx)
    try:
        await ctx.reply(text)
    except Exception as exc:
        logger.error("Command %s failed to reply: %s", label, type(exc).__name__)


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

    async def guarded(*args: Any, **kwargs: Any) -> Any:
        try:
            return await callback(*args, **kwargs)
        except commands.CommandError:
            raise
        except Exception as exc:
            log_failure(f"Command {qualified_name}", exc)
            ctx = _find_context(args)
            if ctx is not None:
                await safe_reply(ctx, ERROR, command_name=qualified_name)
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
            await _reply_interaction(interaction)

    setattr(guarded, _GUARDED, True)
    return guarded


async def _reply_interaction(interaction: Any) -> None:
    try:
        response = interaction.response
        if response.is_done():
            await interaction.followup.send(ERROR, ephemeral=True)
            return
        await response.send_message(ERROR, ephemeral=True)
    except Exception as exc:
        logger.error("Settings panel failed to reply: %s", type(exc).__name__)
