"""Voice-channel join/leave and internet radio."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import discord
from discord.ext import commands

from ebilbot.command_guard import log_failure, safe_reply
from ebilbot.domain.failures import public_failure_reason
from ebilbot.domain.media import lookup_failure_reason, parse_media_request
from ebilbot.domain.radio import (
    DEBUG_STREAM_URL,
    DEBUG_VARIANTS,
    DEBUG_WAIT_SECONDS,
    DFM,
    OPUS_FFMPEG,
    OPUS_RECORD,
    ROTATION,
    SELECTABLE,
    STABLE_FFMPEG,
    TEST_STATIONS,
    TEST_WAIT_SECONDS,
    resolve_station,
)
from ebilbot.integrations.media import PipedTrack, ResolvedTrack
from ebilbot.registry import Feature, registry

logger = logging.getLogger(__name__)


@registry.feature
class VoiceFeature(Feature):
    title = "🎵 Музыка и радио"
    order = 50

    async def cog_check(self, ctx: commands.Context[Any]) -> bool:
        if ctx.guild is None:
            return True
        chosen = self.services.store.radio_channel(ctx.guild.id)
        if chosen is None or ctx.channel.id == chosen:
            return True
        await ctx.reply(f"Голосовые команды доступны в <#{chosen}>.")
        return False

    @commands.command(name="join", aliases=["подключиться"], brief="подключиться к вашему голосовому каналу")
    @commands.guild_only()
    async def join(self, ctx: commands.Context[Any]) -> None:
        channel = _author_channel(ctx)
        if channel is None:
            await ctx.reply("❌ Вы не подключены к голосовому каналу!")
            return
        if ctx.voice_client is not None:
            current = getattr(ctx.voice_client.channel, "name", "голосовой")
            await ctx.reply(f"✅ Я уже в канале **{current}**")
            return
        blocked = _voice_block_reason(ctx, channel)
        if blocked is not None:
            await ctx.reply(blocked)
            return
        try:
            await channel.connect(reconnect=True, self_deaf=True)
        except discord.ClientException as exc:
            log_failure("Voice connect", exc)
            await safe_reply(ctx, f"❌ Ошибка подключения: {exc}", command_name="join")
            return
        await ctx.reply(f"✅ Подключился к каналу **{channel.name}**")

    @commands.command(name="leave", aliases=["отключиться"], brief="выйти из голосового канала")
    @commands.guild_only()
    async def leave(self, ctx: commands.Context[Any]) -> None:
        voice = ctx.voice_client
        if voice is None:
            await ctx.reply("❌ Я не подключен к голосовому каналу")
            return
        await voice.disconnect(force=False)
        await ctx.reply("✅ Отключился от голосового канала")

    @commands.command(name="stop", aliases=["стоп"], brief="остановить воспроизведение")
    @commands.guild_only()
    async def stop(self, ctx: commands.Context[Any]) -> None:
        voice = ctx.voice_client
        if isinstance(voice, discord.VoiceClient) and (voice.is_playing() or voice.is_paused()):
            voice.stop()
            await ctx.reply("⏹️ Воспроизведение остановлено")
            return
        await ctx.reply("❌ Ничего не воспроизводится")

    @commands.command(name="play", aliases=["играть", "музыка"], brief="включить трек по ссылке или названию")
    @commands.guild_only()
    async def play(self, ctx: commands.Context[Any], *, query: str) -> None:
        parsed = parse_media_request(query)
        if isinstance(parsed, str):
            await ctx.reply(parsed)
            return
        voice = await self._ensure_playback(ctx)
        if voice is None:
            return
        status = await ctx.send("🔄 Ищу аудио...")
        resolved = await self.services.media.resolve(parsed)
        if isinstance(resolved, str):
            await status.edit(content=f"❌ {resolved}")
            return
        failure = await self._play_page(voice, resolved)
        if failure is not None:
            await status.edit(content=f"❌ {failure}")
            return
        embed = discord.Embed(title="🎵 Сейчас играет", description=resolved.title, color=0x00FF00)
        embed.add_field(name="Команды", value="`!stop` — остановить", inline=True)
        await status.edit(content="", embed=embed)

    @commands.command(name="radio", aliases=["радио"], brief="включить первую доступную станцию")
    @commands.guild_only()
    async def radio(self, ctx: commands.Context[Any]) -> None:
        voice = await self._ensure_playback(ctx)
        if voice is None:
            return
        status = await ctx.send("🔄 Ищу рабочую радиостанцию...")
        for station in ROTATION:
            await status.edit(content=f"🔄 Пробую **{station.name}**...")
            playing = await self._attempt(voice, station.url, STABLE_FFMPEG, station.name)
            if playing:
                embed = discord.Embed(
                    title="📻 Радио включено!",
                    description=f"**{station.name}**\n{station.description}",
                    color=0x00FF00,
                )
                embed.add_field(name="Статус", value="🔴 В эфире", inline=True)
                embed.add_field(name="Качество", value="Высокое", inline=True)
                embed.add_field(name="Команды", value="`!stop` — остановить", inline=True)
                await status.edit(content="", embed=embed)
                return
        await status.edit(
            content=(
                "❌ Станции не заиграли. Проверьте, что на сервере есть `ffmpeg` "
                "и бот может открыть поток. Если бот в канале, но тишина — "
                "нужно право Speak и исходящий UDP до Discord."
            )
        )

    @commands.command(name="radio_simple", aliases=["радио_простое"], brief="включить DFM без перебора станций")
    @commands.guild_only()
    async def radio_simple(self, ctx: commands.Context[Any]) -> None:
        voice = await self._ensure_playback(ctx)
        if voice is None:
            return
        await ctx.send("🔄 Подключаюсь к DFM (упрощенный режим)...")
        playing = await self._attempt(voice, DFM.url, STABLE_FFMPEG, "DFM")
        if not playing:
            await ctx.reply("❌ Не удалось запустить DFM. Попробуйте `!radio_select dfm`")
            return
        embed = discord.Embed(title="📻 DFM включено!", description="**DFM** — Танцевальная музыка", color=0x00FF00)
        embed.add_field(name="Режим", value="Упрощенный", inline=True)
        embed.add_field(name="Статус", value="🔴 Играет", inline=True)
        await ctx.reply(embed=embed)

    @commands.command(name="radio_select", aliases=["радио_выбор"], brief="список станций или запуск одной из них")
    @commands.guild_only()
    async def radio_select(self, ctx: commands.Context[Any], station_name: str | None = None) -> None:
        if not station_name:
            await ctx.reply(embed=_catalog_embed())
            return
        station = resolve_station(station_name)
        if station is None:
            await ctx.reply(
                f"❌ Станция '{station_name}' не найдена. Используйте `!radio_select` для списка станций."
            )
            return
        voice = await self._ensure_playback(ctx)
        if voice is None:
            return
        status = await ctx.send(f"🔄 Подключаюсь к **{station.name}**...")
        playing = await self._attempt(voice, station.url, STABLE_FFMPEG, station.name)
        if not playing:
            await status.edit(content=f"❌ Не удалось подключиться к **{station.name}**. Попробуйте другую станцию.")
            return
        embed = discord.Embed(
            title=f"{station.emoji} {station.name} включено!",
            description=station.description,
            color=0x00FF00,
        )
        embed.add_field(name="Статус", value="🔴 В эфире", inline=True)
        embed.add_field(name="Команды", value="`!stop` — остановить\n`!radio_select` — сменить", inline=True)
        embed.add_field(name="URL", value=f"`{station.url}`", inline=False)
        await status.edit(content="", embed=embed)

    @commands.command(name="radio_fix", aliases=["радио_фикс"], brief="включить Radio Record через Opus")
    @commands.guild_only()
    async def radio_fix(self, ctx: commands.Context[Any]) -> None:
        voice = await self._ensure_playback(ctx)
        if voice is None:
            return
        await ctx.send("🔄 Пробую Opus кодек...")
        playing = await self._attempt(voice, OPUS_RECORD.url, OPUS_FFMPEG, "Radio Record")
        if not playing:
            await ctx.reply("❌ Opus кодек тоже не работает. Проверьте настройки FFmpeg.")
            return
        embed = discord.Embed(
            title="📻 Радио включено! (Opus)",
            description="Воспроизводится: **Radio Record**",
            color=0x00FF00,
        )
        embed.add_field(name="Кодек", value="Opus", inline=True)
        embed.add_field(name="Статус", value="🔴 В эфире", inline=True)
        await ctx.reply(embed=embed)

    @commands.command(name="radio_debug", aliases=["радио_дебуг"], brief="перебрать настройки FFmpeg")
    @commands.guild_only()
    async def radio_debug(self, ctx: commands.Context[Any]) -> None:
        voice = await self._ensure_playback(ctx)
        if voice is None:
            return
        embed = discord.Embed(title="🔧 Диагностика радио", color=0x0099FF)
        for name, options in DEBUG_VARIANTS:
            await self._halt(voice)
            await ctx.send(f"🔄 Тестирую: **{name}**")
            try:
                source = _ffmpeg_source(DEBUG_STREAM_URL, options, opus=False)
                voice.play(source, after=_after(name))
                await asyncio.sleep(DEBUG_WAIT_SECONDS)
                if voice.is_playing():
                    embed.add_field(name=f"✅ {name}", value="Воспроизводится успешно", inline=False)
                    break
                embed.add_field(name=f"❌ {name}", value="Не воспроизводится", inline=False)
            except Exception as exc:
                log_failure(f"Radio debug {name}", exc)
                embed.add_field(name=f"❌ {name}", value=f"Ошибка: {str(exc)[:100]}", inline=False)
        await ctx.reply(embed=embed)

    @commands.command(name="radio_test", aliases=["радио_тест"], brief="проверить тестовые потоки")
    @commands.guild_only()
    async def radio_test(self, ctx: commands.Context[Any]) -> None:
        voice = await self._ensure_playback(ctx)
        if voice is None:
            return
        embed = discord.Embed(title="🔧 Тест радиостанций", color=0x0099FF)
        for station in TEST_STATIONS:
            await self._halt(voice)
            try:
                source = _ffmpeg_source(station.url, OPUS_FFMPEG, opus=False)
                voice.play(source, after=_after(station.name))
                await asyncio.sleep(TEST_WAIT_SECONDS)
                if voice.is_playing():
                    embed.add_field(name=f"✅ {station.name}", value=f"Работает\n`{station.url}`", inline=False)
                    voice.stop()
                else:
                    embed.add_field(name=f"❌ {station.name}", value=f"Не работает\n`{station.url}`", inline=False)
            except Exception as exc:
                log_failure(f"Radio test {station.name}", exc)
                embed.add_field(
                    name=f"❌ {station.name}",
                    value=f"Ошибка: {str(exc)[:100]}\n`{station.url}`",
                    inline=False,
                )
        await ctx.reply(embed=embed)

    async def _ensure_playback(self, ctx: commands.Context[Any]) -> Any:
        channel = _author_channel(ctx)
        if channel is None:
            await ctx.reply("❌ Вы не подключены к голосовому каналу!")
            return None
        blocked = _voice_block_reason(ctx, channel)
        if blocked is not None:
            await ctx.reply(blocked)
            return None
        voice = ctx.voice_client
        if voice is None:
            try:
                voice = await channel.connect(reconnect=True, self_deaf=True)
            except discord.ClientException as exc:
                log_failure("Voice connect", exc)
                await safe_reply(ctx, f"❌ Ошибка подключения: {exc}", command_name="radio")
                return None
        if not isinstance(voice, discord.VoiceClient):
            await ctx.reply("❌ Голосовое соединение ещё не готово. Повторите команду.")
            return None
        if voice.channel is not channel:
            await voice.move_to(channel)
        if not voice.is_connected():
            await ctx.reply("❌ Голосовое соединение ещё не готово. Повторите команду.")
            return None
        blocked = _voice_block_reason(ctx, channel)
        if blocked is not None:
            await ctx.reply(blocked)
            return None
        await self._halt(voice)
        return voice

    async def _halt(self, voice: Any) -> None:
        if voice.is_playing() or voice.is_paused():
            voice.stop()
            await asyncio.sleep(self.services.settings.radio_stop_seconds)

    async def _attempt(
        self,
        voice: Any,
        url: str,
        options: dict[str, str],
        label: str,
    ) -> bool:
        await self._halt(voice)
        try:
            if await self._play_once(voice, url, options, label, opus=True):
                return True
            await self._halt(voice)
            if await self._play_once(voice, url, options, label, opus=False):
                return True
            logger.warning("Radio stream %s did not stay up", label)
            return False
        except Exception as exc:
            log_failure(f"Playback {label}", exc)
            if voice.is_playing():
                voice.stop()
            await asyncio.sleep(self.services.settings.radio_stop_seconds)
            return False

    async def _play_page(self, voice: Any, track: ResolvedTrack) -> str | None:
        await self._halt(voice)
        source: PipedTrack | None = None
        try:
            source = PipedTrack(track.page_url, self.services.settings.youtube_cookies)
            voice.play(source, after=_after(track.title))
            # yt-dlp often needs several seconds before ffmpeg emits the first PCM.
            limit = max(self.services.settings.radio_stabilize_seconds, 12.0)
            waited = 0.0
            while waited < limit:
                await asyncio.sleep(0.5)
                waited += 0.5
                if not voice.is_connected():
                    break
                if not voice.is_playing() and waited >= self.services.settings.radio_stabilize_seconds:
                    break
            if voice.is_playing() and voice.is_connected():
                return None
            logger.warning("Media page did not stay up")
            detail = source.failure_detail()
            youtube = "youtu" in track.page_url
            source.cleanup()
            if detail.strip():
                return lookup_failure_reason(detail, youtube=youtube)
            return "Поток нашёлся, но воспроизведение не началось. Проверьте ffmpeg и журнал бота."
        except Exception as exc:
            log_failure("Media playback", exc)
            if source is not None:
                source.cleanup()
            if voice.is_playing():
                voice.stop()
            return f"Не удалось начать воспроизведение: {public_failure_reason(exc)}"

    async def _play_once(
        self,
        voice: Any,
        url: str,
        options: dict[str, str],
        label: str,
        *,
        opus: bool,
    ) -> bool:
        try:
            source = _ffmpeg_source(url, options, opus=opus)
            voice.play(source, after=_after(label))
            await asyncio.sleep(self.services.settings.radio_stabilize_seconds)
            return bool(voice.is_playing()) and bool(voice.is_connected())
        except Exception as exc:
            log_failure(f"Playback {label}", exc)
            if voice.is_playing():
                voice.stop()
            return False


def _ffmpeg_source(url: str, options: dict[str, str], *, opus: bool) -> discord.AudioSource:
    before_options = options.get("before_options")
    extra = options.get("options")
    if opus:
        return discord.FFmpegOpusAudio(url, before_options=before_options, options=extra)
    return discord.FFmpegPCMAudio(url, before_options=before_options, options=extra)


def _voice_block_reason(
    ctx: commands.Context[Any],
    channel: discord.VoiceChannel | discord.StageChannel,
) -> str | None:
    guild = ctx.guild
    me = None if guild is None else guild.me
    if me is None:
        return None
    permissions = channel.permissions_for(me)
    if not permissions.connect:
        return "❌ Нет права подключаться к этому голосовому каналу."
    if not permissions.speak:
        return "❌ Нет права Speak в этом голосовом канале. Без него бот заходит, но звука нет."
    voice = me.voice
    if voice is not None and (voice.mute or voice.deaf):
        return "❌ Бот замьючен или оглушён на сервере, звук не пройдёт."
    if isinstance(channel, discord.StageChannel) and voice is not None and voice.suppress:
        return "❌ На этой сцене бот не спикер, звук не пройдёт."
    return None


def _author_channel(ctx: commands.Context[Any]) -> discord.VoiceChannel | discord.StageChannel | None:
    voice = getattr(ctx.author, "voice", None)
    channel = getattr(voice, "channel", None)
    if isinstance(channel, (discord.VoiceChannel, discord.StageChannel)):
        return channel
    return None


def _after(label: str) -> Any:
    def callback(error: BaseException | None) -> None:
        if error is not None:
            log_failure(f"Player {label}", error)
        else:
            logger.info("Player %s stopped", label)

    return callback


def _catalog_embed() -> discord.Embed:
    embed = discord.Embed(
        title="📻 Доступные радиостанции",
        description="Выберите радиостанцию командой `!radio_select <название>`",
        color=0x0099FF,
    )
    for station in SELECTABLE:
        embed.add_field(
            name=f"{station.emoji} {station.name}",
            value=f"`!radio_select {station.key}`\n{station.description}",
            inline=True,
        )
    embed.set_footer(text="Пример: !radio_select dfm")
    return embed
