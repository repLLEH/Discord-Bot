"""Discord client, channel gate, and command-error replies."""

from __future__ import annotations

import logging
from typing import Any

import aiohttp
import discord
from discord.ext import commands

from ebilbot.access import command_allowed
from ebilbot.config import Settings
from ebilbot.features import discover_features
from ebilbot.http_client import AiohttpHttpClient
from ebilbot.phrases import BAD_ARGS, ERROR, GUILD_ONLY, MISSING_ARGS, NO_ADMIN, READY, UNKNOWN
from ebilbot.registry import registry
from ebilbot.services import Services, build_services

logger = logging.getLogger(__name__)


def _intents() -> discord.Intents:
    intents = discord.Intents.default()
    intents.message_content = True
    # Join, leave, and nick/role updates. Also enable Server Members Intent in the portal.
    intents.members = True
    return intents


class EbilBot(commands.Bot):
    def __init__(self, settings: Settings) -> None:
        super().__init__(
            command_prefix=settings.command_prefix,
            intents=_intents(),
            case_insensitive=True,
            help_command=None,
        )
        self.settings = settings
        self.services: Services | None = None

    async def setup_hook(self) -> None:
        session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20))
        self.services = build_services(self.settings, AiohttpHttpClient(session))
        await self.load_features()

    async def load_features(self) -> None:
        if self.services is None:
            raise RuntimeError("Services are not attached")
        discover_features()
        await registry.load(self, self.services)

    async def close(self) -> None:
        try:
            if self.services is not None:
                await self.services.http.close()
        finally:
            await super().close()

    async def on_ready(self) -> None:
        prefix = self.settings.command_prefix
        await self.change_presence(activity=discord.Game(name=f"{prefix}помощь"))
        logger.info("%s Logged in as %s", READY, self.user)

    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or self.services is None:
            return
        context = await self.get_context(message)
        looks_like_command = message.content.startswith(self.settings.command_prefix)
        if looks_like_command and not self._allowed(context):
            return
        await self._maybe_wave(message)
        if looks_like_command:
            await self.process_commands(message)

    async def on_command_error(self, context: commands.Context[Any], error: commands.CommandError) -> None:
        prefix = self.settings.command_prefix
        if isinstance(error, commands.CommandInvokeError):
            logger.error("Command %s failed", context.command, exc_info=error.original)
            await context.reply(ERROR)
            return
        if isinstance(error, commands.CommandNotFound):
            await context.reply(UNKNOWN.format(prefix=prefix))
            return
        if isinstance(error, commands.MissingPermissions):
            await context.reply(NO_ADMIN)
            return
        if isinstance(error, commands.MissingRequiredArgument):
            await context.reply(MISSING_ARGS.format(prefix=prefix))
            return
        if isinstance(error, commands.NoPrivateMessage):
            await context.reply(GUILD_ONLY)
            return
        if isinstance(error, commands.UserInputError):
            await context.reply(BAD_ARGS.format(prefix=prefix))
            return
        if isinstance(error, commands.CheckFailure):
            return
        logger.error("Unhandled command error: %s", error)
        await context.reply(ERROR)

    def _allowed(self, context: commands.Context[Any]) -> bool:
        if self.services is None:
            return False
        guild_id = context.guild.id if context.guild is not None else None
        channel_id = context.channel.id if context.channel is not None else None
        return command_allowed(
            self.services.store,
            guild_id=guild_id,
            channel_id=channel_id,
            command_root=_command_root(context),
            is_administrator=_is_administrator(context),
        )

    async def _maybe_wave(self, message: discord.Message) -> None:
        if self.user is None or not self.user.mentioned_in(message) or self.services is None:
            return
        if message.guild is not None and not self.services.store.allows(message.guild.id, message.channel.id):
            return
        try:
            await message.add_reaction("👋")
        except discord.HTTPException:
            logger.debug("Could not add a mention reaction", exc_info=True)


def _command_root(context: commands.Context[Any]) -> str | None:
    command: commands.Command[Any, ..., Any] | None = context.command
    if command is None:
        return None
    while isinstance(command.parent, commands.Command):
        command = command.parent
    return command.name


def _is_administrator(context: commands.Context[Any]) -> bool:
    permissions = getattr(context.author, "guild_permissions", None)
    return bool(permissions and permissions.administrator)
