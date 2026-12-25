"""Discord client, channel gate, and command-error replies."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import aiohttp
import discord
from discord.ext import commands

from ebilbot.access import command_allowed
from ebilbot.command_guard import log_failure, safe_reply
from ebilbot.domain.failures import command_failure_text
from ebilbot.domain.cleanup import should_cleanup_bot_message
from ebilbot.domain.social_links import SOCIAL_REPLY_PREFIX
from ebilbot.config import Settings
from ebilbot.features import discover_features
from ebilbot.http_client import AiohttpHttpClient
from ebilbot.phrases import BAD_ARGS, GUILD_ONLY, MISSING_ARGS, NO_ADMIN, READY, UNKNOWN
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
        self._cleanup_tasks: set[asyncio.Task[None]] = set()
        self._held_cleanup: set[int] = set()
        self._lavalink_task: asyncio.Task[None] | None = None

    async def setup_hook(self) -> None:
        session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20), cookie_jar=aiohttp.DummyCookieJar())
        self.services = build_services(self.settings, AiohttpHttpClient(session))
        _warn_if_voice_crypto_is_incompatible()
        await self._connect_lavalink()
        self._start_lavalink_watch()
        await self.load_features()
        try:
            await self.tree.sync()
        except discord.HTTPException as exc:
            logger.warning("Could not sync slash commands; check applications.commands scope: %s", exc.status)

    async def _connect_lavalink(self) -> None:
        if self.services is None or not self.settings.enable_background_tasks:
            return
        audio = self.services.audio
        connect = getattr(audio, "connect", None)
        if not callable(connect):
            return
        if not self.settings.lavalink_password:
            logger.error("LAVALINK_PASSWORD is empty; voice playback will fail")
            return
        last_error = "Error"
        for attempt in range(1, 16):
            try:
                await connect(self)
                return
            except Exception as exc:
                last_error = type(exc).__name__
                logger.warning("Lavalink is not ready yet (%s/15): %s", attempt, last_error)
                await asyncio.sleep(2)
        logger.error("Could not connect to Lavalink: %s", last_error)

    def _start_lavalink_watch(self) -> None:
        if self.services is None or not self.settings.enable_background_tasks:
            return
        if self._lavalink_task is None or self._lavalink_task.done():
            self._lavalink_task = asyncio.create_task(self._watch_lavalink())

    async def _watch_lavalink(self) -> None:
        while True:
            await asyncio.sleep(5)
            if self.services is None or not self.settings.lavalink_password:
                continue
            audio = self.services.audio
            if audio.ready():
                continue
            connect = getattr(audio, "connect", None)
            if not callable(connect):
                continue
            try:
                await connect(self)
            except Exception as exc:
                logger.warning("Lavalink reconnect failed: %s", type(exc).__name__)

    async def load_features(self) -> None:
        if self.services is None:
            raise RuntimeError("Services are not attached")
        discover_features()
        await registry.load(self, self.services)

    async def close(self) -> None:
        try:
            for task in self._cleanup_tasks:
                task.cancel()
            if self._cleanup_tasks:
                await asyncio.gather(*self._cleanup_tasks, return_exceptions=True)
            if self._lavalink_task is not None:
                self._lavalink_task.cancel()
                await asyncio.gather(self._lavalink_task, return_exceptions=True)
            if self.services is not None:
                await self.services.audio.close()
                await self.services.http.close()
        finally:
            await super().close()

    async def on_ready(self) -> None:
        prefix = self.settings.command_prefix
        await self.change_presence(activity=discord.Game(name=f"{prefix}помощь"))
        logger.info("%s Logged in as %s", READY, self.user)

    async def on_message(self, message: discord.Message) -> None:
        if self.user is not None and message.author.id == self.user.id:
            self._schedule_cleanup(message)
            return
        if message.author.bot or self.services is None:
            return
        context = await self.get_context(message)
        looks_like_command = message.content.startswith(self.settings.command_prefix)
        if looks_like_command and not self._allowed(context):
            return
        await self._maybe_wave(message)
        if looks_like_command:
            await self.invoke(context)

    async def on_command_error(self, context: commands.Context[Any], error: commands.CommandError) -> None:
        try:
            await self._reply_command_error(context, error)
        except Exception as exc:
            log_failure("Command error handler", exc)

    async def _reply_command_error(self, context: commands.Context[Any], error: commands.CommandError) -> None:
        prefix = self.settings.command_prefix
        name = _logged_command_name(context)
        if isinstance(error, commands.CommandInvokeError):
            log_failure(f"Command {name}", error.original)
            await safe_reply(context, command_failure_text(error.original), command_name=name)
            return
        if isinstance(error, commands.CommandNotFound):
            logger.info("Unknown command")
            await safe_reply(context, UNKNOWN.format(prefix=prefix), command_name=name, redirect=False)
            return
        if isinstance(error, commands.MissingPermissions):
            logger.info("Command %s rejected: %s", name, type(error).__name__)
            await safe_reply(context, NO_ADMIN, command_name=name)
            return
        if isinstance(error, commands.MissingRequiredArgument):
            logger.info("Command %s rejected: %s", name, type(error).__name__)
            await safe_reply(context, MISSING_ARGS.format(prefix=prefix), command_name=name, redirect=False)
            return
        if isinstance(error, commands.NoPrivateMessage):
            logger.info("Command %s rejected: %s", name, type(error).__name__)
            await safe_reply(context, GUILD_ONLY, command_name=name)
            return
        if isinstance(error, commands.UserInputError):
            logger.info("Command %s rejected: %s", name, type(error).__name__)
            await safe_reply(context, BAD_ARGS.format(prefix=prefix), command_name=name)
            return
        if isinstance(error, commands.CheckFailure):
            logger.info("Command %s rejected: %s", name, type(error).__name__)
            return
        log_failure(f"Command {name}", error)
        await safe_reply(context, command_failure_text(error), command_name=name)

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

    def hold_cleanup(self, message: Any) -> None:
        """Keep a progress message until the command finishes editing it."""

        message_id = getattr(message, "id", None)
        if isinstance(message_id, int):
            self._held_cleanup.add(message_id)

    def release_cleanup(self, message: Any) -> None:
        """Allow the usual bot-message timer after the command is done with it."""

        message_id = getattr(message, "id", None)
        if isinstance(message_id, int):
            self._held_cleanup.discard(message_id)
        if isinstance(message, discord.Message):
            self._schedule_cleanup(message)

    def _schedule_cleanup(self, message: discord.Message) -> None:
        if self.services is None or message.guild is None:
            return
        message_id = getattr(message, "id", None)
        if isinstance(message_id, int) and message_id in self._held_cleanup:
            return
        if message.content.startswith(SOCIAL_REPLY_PREFIX):
            return
        settings = self.services.store.cleanup_settings(message.guild.id)
        protected = self.services.store.protected_message_channels(message.guild.id)
        if not should_cleanup_bot_message(
            enabled=settings.enabled,
            channel_id=message.channel.id,
            protected_channel_ids=protected,
            has_components=bool(message.components),
        ):
            return
        task = asyncio.create_task(self._delete_later(message, settings.seconds))
        self._cleanup_tasks.add(task)
        task.add_done_callback(self._cleanup_tasks.discard)

    async def _delete_later(self, message: discord.Message, seconds: int) -> None:
        try:
            await asyncio.sleep(seconds)
            held_id = getattr(message, "id", None)
            if isinstance(held_id, int) and held_id in self._held_cleanup:
                return
            await message.delete()
        except (discord.HTTPException, discord.NotFound):
            logger.info("Could not delete bot message %s", message.id)
        except Exception as exc:
            log_failure("Bot message cleanup", exc)

    async def _maybe_wave(self, message: discord.Message) -> None:
        if self.user is None or not self.user.mentioned_in(message) or self.services is None:
            return
        if message.guild is not None and not self.services.store.allows(message.guild.id, message.channel.id):
            return
        try:
            await message.add_reaction("👋")
        except discord.HTTPException:
            logger.debug("Could not add a mention reaction", exc_info=True)


def _warn_if_voice_crypto_is_incompatible() -> None:
    """discord.py 2.7.1 cannot finish DAVE with davey 0.2: the bot joins and stays silent."""

    try:
        from importlib.metadata import version

        installed = version("davey")
    except Exception:
        logger.error("davey is not installed; voice playback will fail")
        return
    parts = installed.split(".")
    try:
        major = int(parts[0])
        minor = int(parts[1])
    except (IndexError, ValueError):
        logger.error("davey version is unreadable; voice playback may stay silent")
        return
    if major != 0 or minor >= 2:
        logger.error("davey %s is incompatible with discord.py 2.7 voice; install davey<0.2", installed)


def _logged_command_name(context: commands.Context[Any]) -> str:
    command = context.command
    qualified = getattr(command, "qualified_name", None)
    if isinstance(qualified, str) and qualified:
        return qualified
    return "unknown"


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
