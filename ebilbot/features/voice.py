"""Voice-channel join/leave, playback queue, and internet radio."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from typing import Any, TypeGuard

import discord
from discord.ext import commands

from ebilbot.command_guard import log_failure, safe_reply
from ebilbot.domain.failures import public_failure_reason
from ebilbot.domain.media import MediaRequest, lookup_failure_reason, parse_media_request
from ebilbot.domain.player import volume_factor
from ebilbot.domain.queue import IDLE_DISCONNECT_SECONDS, QUEUE_PAGE_SIZE, QueuedTrack, TrackQueue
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
from ebilbot.integrations.media import CollectedTracks, PipedTrack, ResolvedTrack
from ebilbot.registry import Feature, registry
from ebilbot.services import Services

logger = logging.getLogger(__name__)


@dataclass
class GuildPlayback:
    """Per-guild music queue and the timers that belong to it."""

    queue: TrackQueue = field(default_factory=TrackQueue)
    announce_channel_id: int | None = None
    generation: int = 0
    idle_task: asyncio.Task[None] | None = None
    radio: bool = False
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    panel_message: Any = None


@registry.feature
class VoiceFeature(Feature):
    title = "🎵 Музыка и радио"
    order = 50

    def __init__(self, bot: commands.Bot, services: Services) -> None:
        super().__init__(bot, services)
        self._sessions: dict[int, GuildPlayback] = {}

    async def cog_unload(self) -> None:
        for session in self._sessions.values():
            self._cancel_idle(session)
        self._sessions.clear()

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
        session = self._session(ctx)
        session.announce_channel_id = ctx.channel.id
        self._arm_idle(ctx, session)
        await ctx.reply(f"✅ Подключился к каналу **{channel.name}**")

    @commands.command(name="leave", aliases=["отключиться"], brief="выйти из голосового канала")
    @commands.guild_only()
    async def leave(self, ctx: commands.Context[Any]) -> None:
        voice = ctx.voice_client
        if voice is None:
            await ctx.reply("❌ Я не подключен к голосовому каналу")
            return
        session = self._session(ctx)
        self._cancel_idle(session)
        session.generation += 1
        session.queue.clear_all()
        session.radio = False
        session.panel_message = None
        await voice.disconnect(force=False)
        await ctx.reply("✅ Отключился от голосового канала")

    @commands.command(name="stop", aliases=["стоп"], brief="остановить звук и очистить очередь")
    @commands.guild_only()
    async def stop(self, ctx: commands.Context[Any]) -> None:
        voice = ctx.voice_client
        session = self._session(ctx)
        playing = _voice_busy(voice)
        if not playing and session.queue.is_idle() and not session.radio:
            await ctx.reply("❌ Ничего не воспроизводится")
            return
        session.generation += 1
        session.queue.clear_all()
        session.radio = False
        if _is_voice_client(voice) and _voice_busy(voice):
            voice.stop()
        self._arm_idle(ctx, session)
        await ctx.reply("⏹️ Воспроизведение остановлено, очередь очищена")
        await self.refresh_player_panel(0 if ctx.guild is None else ctx.guild.id)

    @commands.command(name="play", aliases=["играть", "музыка"], brief="включить трек или добавить его в очередь")
    @commands.guild_only()
    async def play(self, ctx: commands.Context[Any], *, query: str) -> None:
        parsed = parse_media_request(query)
        if isinstance(parsed, str):
            await ctx.reply(parsed)
            return
        voice = await self._ensure_voice(ctx)
        if voice is None:
            return
        status = await ctx.send("🔄 Ищу аудио...")
        collected = await self.services.media.collect(parsed)
        if isinstance(collected, str):
            await status.edit(content=f"❌ {collected}")
            if not _voice_busy(voice) and self._session(ctx).queue.is_idle():
                self._arm_idle(ctx, self._session(ctx))
            return
        session = self._session(ctx)
        session.announce_channel_id = ctx.channel.id
        async with session.lock:
            if session.radio:
                await self._halt(voice)
                session.radio = False
                session.queue.clear_all()
            busy = _voice_busy(voice) or session.queue.current is not None
            added, dropped = session.queue.enqueue(collected.tracks)
            if added == 0:
                await status.edit(content="❌ Очередь заполнена, больше треков не добавляю.")
                return
            if busy:
                await status.edit(content=_queued_reply(collected, added, dropped, session.queue))
                return
            started = await self._start_next_locked(ctx, voice, session)
        if started is None:
            await status.edit(content="❌ Не удалось начать ни один трек из этого запроса.")
            self._arm_idle(ctx, session)
            return
        if isinstance(started, str):
            await status.edit(content=f"❌ {started}")
            self._arm_idle(ctx, session)
            return
        embed = _now_playing_embed(
            started.title,
            queued=len(session.queue.upcoming),
            volume=self.services.store.player_volume(0 if ctx.guild is None else ctx.guild.id),
        )
        extra = _collect_note(collected, added, dropped)
        await status.edit(content=extra, embed=embed)
        await self.refresh_player_panel(0 if ctx.guild is None else ctx.guild.id)

    @commands.command(name="очередь", aliases=["queue"], brief="показать текущий трек и очередь")
    @commands.guild_only()
    async def show_queue(self, ctx: commands.Context[Any]) -> None:
        session = self._session(ctx)
        await ctx.reply(_render_queue(session))

    @commands.command(name="пропустить", aliases=["skip", "скип"], brief="пропустить текущий трек")
    @commands.guild_only()
    async def skip(self, ctx: commands.Context[Any]) -> None:
        voice = ctx.voice_client
        session = self._session(ctx)
        if session.radio:
            await ctx.reply("❌ Сейчас играет радио. Остановите его командой `!stop`.")
            return
        if session.queue.current is None and not _voice_busy(voice):
            await ctx.reply("❌ Сейчас ничего не играет.")
            return
        skipped = session.queue.current.title if session.queue.current is not None else "трек"
        session.generation += 1
        if _is_voice_client(voice) and _voice_busy(voice):
            voice.stop()
        if not _is_voice_client(voice):
            session.queue.clear_all()
            await ctx.reply("❌ Я не подключен к голосовому каналу")
            return
        async with session.lock:
            started = await self._start_next_locked(ctx, voice, session)
        if started is None:
            self._arm_idle(ctx, session)
            await ctx.reply(f"⏭️ Пропустил **{skipped}**. Очередь пуста.")
            return
        if isinstance(started, str):
            self._arm_idle(ctx, session)
            await ctx.reply(f"❌ {started}")
            return
        await ctx.reply(
            embed=_now_playing_embed(
                started.title,
                queued=len(session.queue.upcoming),
                volume=self.services.store.player_volume(0 if ctx.guild is None else ctx.guild.id),
            )
        )
        await self.refresh_player_panel(0 if ctx.guild is None else ctx.guild.id)

    @commands.command(name="убрать", aliases=["remove"], brief="убрать трек из очереди по номеру")
    @commands.guild_only()
    async def remove_queued(self, ctx: commands.Context[Any], position: int) -> None:
        session = self._session(ctx)
        removed = session.queue.remove_upcoming(position)
        if removed is None:
            await ctx.reply("❌ В очереди нет трека с таким номером. Номера показывает `!очередь`.")
            return
        await ctx.reply(f"🗑️ Убрал из очереди: **{removed.title}**")

    @commands.command(name="очистить", aliases=["clear"], brief="очистить очередь, текущий трек не трогать")
    @commands.guild_only()
    async def clear_queue(self, ctx: commands.Context[Any]) -> None:
        session = self._session(ctx)
        removed = session.queue.clear_upcoming()
        if removed == 0:
            await ctx.reply("Очередь уже пуста.")
            return
        await ctx.reply(f"🧹 Очередь очищена, убрано треков: {removed}.")

    @commands.command(name="перемешать", aliases=["shuffle"], brief="перемешать очередь")
    @commands.guild_only()
    async def shuffle_queue(self, ctx: commands.Context[Any]) -> None:
        session = self._session(ctx)
        count = session.queue.shuffle_upcoming()
        if count < 2:
            await ctx.reply("В очереди меньше двух треков, перемешивать нечего.")
            return
        await ctx.reply(f"🔀 Очередь перемешана, треков: {count}.")

    @commands.command(name="сейчас", aliases=["now", "np"], brief="показать, что играет сейчас")
    @commands.guild_only()
    async def now_playing(self, ctx: commands.Context[Any]) -> None:
        session = self._session(ctx)
        if session.radio:
            await ctx.reply("📻 Сейчас играет радио.")
            return
        current = session.queue.current
        if current is None:
            await ctx.reply("❌ Сейчас ничего не играет.")
            return
        paused = bool(getattr(ctx.voice_client, "is_paused", lambda: False)())
        title = f"⏸️ Пауза: {current.title}" if paused else current.title
        await ctx.reply(
            embed=_now_playing_embed(
                title,
                queued=len(session.queue.upcoming),
                volume=self.services.store.player_volume(0 if ctx.guild is None else ctx.guild.id),
            )
        )

    @commands.command(name="пауза", aliases=["pause"], brief="поставить текущий трек на паузу")
    @commands.guild_only()
    async def pause(self, ctx: commands.Context[Any]) -> None:
        voice = ctx.voice_client
        if not _is_voice_client(voice) or not voice.is_playing():
            await ctx.reply("❌ Сейчас ничего не играет.")
            return
        voice.pause()
        await ctx.reply("⏸️ Пауза.")
        await self.refresh_player_panel(0 if ctx.guild is None else ctx.guild.id)

    @commands.command(name="продолжить", aliases=["resume"], brief="продолжить трек после паузы")
    @commands.guild_only()
    async def resume(self, ctx: commands.Context[Any]) -> None:
        voice = ctx.voice_client
        if not _is_voice_client(voice) or not voice.is_paused():
            await ctx.reply("❌ Сейчас нет паузы.")
            return
        voice.resume()
        await ctx.reply("▶️ Продолжаю.")
        await self.refresh_player_panel(0 if ctx.guild is None else ctx.guild.id)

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
        session = self._session(ctx)
        session.radio = False
        self._arm_idle(ctx, session)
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
            session = self._session(ctx)
            session.radio = False
            self._arm_idle(ctx, session)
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
            session = self._session(ctx)
            session.radio = False
            self._arm_idle(ctx, session)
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
            session = self._session(ctx)
            session.radio = False
            self._arm_idle(ctx, session)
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
                source = _with_volume(
                    _ffmpeg_source(DEBUG_STREAM_URL, options, opus=False),
                    self.services.store.player_volume(0 if ctx.guild is None else ctx.guild.id),
                )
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
        if not _voice_busy(voice):
            session = self._session(ctx)
            session.radio = False
            self._arm_idle(ctx, session)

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
                source = _with_volume(
                    _ffmpeg_source(station.url, OPUS_FFMPEG, opus=False),
                    self.services.store.player_volume(0 if ctx.guild is None else ctx.guild.id),
                )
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
        if not _voice_busy(voice):
            session = self._session(ctx)
            session.radio = False
            self._arm_idle(ctx, session)

    async def _ensure_voice(self, ctx: commands.Context[Any]) -> Any:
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
                await safe_reply(ctx, f"❌ Ошибка подключения: {exc}", command_name="play")
                return None
        if not _is_voice_client(voice):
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
        self._cancel_idle(self._session(ctx))
        return voice

    async def _ensure_playback(self, ctx: commands.Context[Any]) -> Any:
        voice = await self._ensure_voice(ctx)
        if voice is None:
            return None
        session = self._session(ctx)
        session.generation += 1
        session.queue.clear_all()
        session.radio = True
        session.announce_channel_id = ctx.channel.id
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

    async def _start_next_locked(
        self,
        ctx: commands.Context[Any],
        voice: discord.VoiceClient,
        session: GuildPlayback,
    ) -> QueuedTrack | str | None:
        last_failure: str | None = None
        while True:
            nxt = session.queue.pop_next()
            if nxt is None:
                return last_failure
            resolved = await self.services.media.resolve(MediaRequest(nxt.page_url, None))
            if isinstance(resolved, str):
                logger.warning("Queued track lookup failed")
                last_failure = resolved
                continue
            failure = await self._play_page(voice, resolved, ctx, session)
            if failure is None:
                session.queue.start(QueuedTrack(resolved.title, resolved.page_url))
                return session.queue.current
            last_failure = failure
            logger.warning("Queued track did not start")

    async def _play_page(
        self,
        voice: Any,
        track: ResolvedTrack,
        ctx: commands.Context[Any],
        session: GuildPlayback,
    ) -> str | None:
        await self._halt(voice)
        source: PipedTrack | None = None
        session.generation += 1
        generation = session.generation
        guild_id = 0 if ctx.guild is None else ctx.guild.id
        try:
            source = PipedTrack(track.page_url, self.services.settings.youtube_cookies)
            voice.play(
                _with_volume(source, self.services.store.player_volume(guild_id)),
                after=self._music_after(guild_id, generation, track.title),
            )
            # yt-dlp often needs several seconds before ffmpeg emits the first PCM.
            if self.services.settings.radio_stabilize_seconds <= 0:
                limit = 0.0
            else:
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
                self._cancel_idle(session)
                return None
            if limit <= 0 and voice.is_connected():
                self._cancel_idle(session)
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
            guild = getattr(voice, "guild", None)
            guild_id = 0 if guild is None else int(getattr(guild, "id", 0) or 0)
            voice.play(
                _with_volume(source, self.services.store.player_volume(guild_id)),
                after=self._radio_after(label),
            )
            await asyncio.sleep(self.services.settings.radio_stabilize_seconds)
            return bool(voice.is_playing()) and bool(voice.is_connected())
        except Exception as exc:
            log_failure(f"Playback {label}", exc)
            if voice.is_playing():
                voice.stop()
            return False

    def _music_after(self, guild_id: int, generation: int, label: str) -> Any:
        def callback(error: BaseException | None) -> None:
            if error is not None:
                log_failure(f"Player {label}", error)
            else:
                logger.info("Player %s stopped", label)
            loop = getattr(self.bot, "loop", None)
            if loop is None:
                return
            asyncio.run_coroutine_threadsafe(self._on_music_end(guild_id, generation), loop)

        return callback

    def _radio_after(self, label: str) -> Any:
        def callback(error: BaseException | None) -> None:
            if error is not None:
                log_failure(f"Player {label}", error)
            else:
                logger.info("Player %s stopped", label)

        return callback

    async def _on_music_end(self, guild_id: int, generation: int) -> None:
        session = self._sessions.get(guild_id)
        if session is None or session.generation != generation or session.radio:
            return
        guild = self.bot.get_guild(guild_id)
        voice = None if guild is None else guild.voice_client
        if not _is_voice_client(voice):
            session.queue.clear_all()
            return
        async with session.lock:
            if session.generation != generation:
                return
            started = await self._advance_without_ctx(guild_id, voice, session)
        channel = self._announce_channel(session)
        if started is None:
            session.queue.current = None
            self._arm_idle_guild(guild_id, session, voice)
            await self.refresh_player_panel(guild_id)
            return
        if isinstance(started, str):
            self._arm_idle_guild(guild_id, session, voice)
            if channel is not None:
                await channel.send(f"❌ {started}")
            return
        if channel is not None:
            await channel.send(
                embed=_now_playing_embed(
                    started.title,
                    queued=len(session.queue.upcoming),
                    volume=self.services.store.player_volume(guild_id),
                )
            )
        await self.refresh_player_panel(guild_id)

    async def _advance_without_ctx(
        self,
        guild_id: int,
        voice: discord.VoiceClient,
        session: GuildPlayback,
    ) -> QueuedTrack | str | None:
        last_failure: str | None = None
        while True:
            nxt = session.queue.pop_next()
            if nxt is None:
                return last_failure
            resolved = await self.services.media.resolve(MediaRequest(nxt.page_url, None))
            if isinstance(resolved, str):
                logger.warning("Queued track lookup failed")
                last_failure = resolved
                continue
            failure = await self._play_resolved(voice, resolved, guild_id, session)
            if failure is None:
                session.queue.start(QueuedTrack(resolved.title, resolved.page_url))
                return session.queue.current
            last_failure = failure
            logger.warning("Queued track did not start")

    async def _play_resolved(
        self,
        voice: discord.VoiceClient,
        track: ResolvedTrack,
        guild_id: int,
        session: GuildPlayback,
    ) -> str | None:
        await self._halt(voice)
        source: PipedTrack | None = None
        session.generation += 1
        generation = session.generation
        try:
            source = PipedTrack(track.page_url, self.services.settings.youtube_cookies)
            voice.play(
                _with_volume(source, self.services.store.player_volume(guild_id)),
                after=self._music_after(guild_id, generation, track.title),
            )
            if self.services.settings.radio_stabilize_seconds <= 0:
                self._cancel_idle(session)
                return None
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
                self._cancel_idle(session)
                return None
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
            return f"Не удалось начать воспроизведение: {public_failure_reason(exc)}"

    def _session(self, ctx: commands.Context[Any]) -> GuildPlayback:
        guild_id = 0 if ctx.guild is None else ctx.guild.id
        return self.session_for(guild_id)

    def session_for(self, guild_id: int) -> GuildPlayback:
        session = self._sessions.get(guild_id)
        if session is None:
            session = GuildPlayback()
            self._sessions[guild_id] = session
        return session

    def pause_current(self, voice: Any) -> str:
        if not _is_voice_client(voice) or not voice.is_playing():
            return "❌ Сейчас ничего не играет."
        voice.pause()
        return "⏸️ Пауза."

    def resume_current(self, voice: Any) -> str:
        if not _is_voice_client(voice) or not voice.is_paused():
            return "❌ Сейчас нет паузы."
        voice.resume()
        return "▶️ Продолжаю."

    def stop_current(self, guild_id: int, voice: Any) -> str:
        session = self.session_for(guild_id)
        playing = _voice_busy(voice)
        if not playing and session.queue.is_idle() and not session.radio:
            return "❌ Ничего не воспроизводится"
        session.generation += 1
        session.queue.clear_all()
        session.radio = False
        if _is_voice_client(voice) and _voice_busy(voice):
            voice.stop()
        self._arm_idle_guild(guild_id, session, voice)
        return "⏹️ Воспроизведение остановлено, очередь очищена"

    async def skip_current(self, guild_id: int, voice: Any) -> str:
        session = self.session_for(guild_id)
        if session.radio:
            return "❌ Сейчас играет радио. Остановите его командой `!stop`."
        if session.queue.current is None and not _voice_busy(voice):
            return "❌ Сейчас ничего не играет."
        skipped = session.queue.current.title if session.queue.current is not None else "трек"
        session.generation += 1
        if _is_voice_client(voice) and _voice_busy(voice):
            voice.stop()
        if not _is_voice_client(voice):
            session.queue.clear_all()
            return "❌ Я не подключен к голосовому каналу"
        async with session.lock:
            started = await self._advance_without_ctx(guild_id, voice, session)
        if started is None:
            self._arm_idle_guild(guild_id, session, voice)
            return f"⏭️ Пропустил **{skipped}**. Очередь пуста."
        if isinstance(started, str):
            self._arm_idle_guild(guild_id, session, voice)
            return f"❌ {started}"
        return f"⏭️ Сейчас: **{started.title}**"

    def shuffle_current(self, guild_id: int) -> str:
        count = self.session_for(guild_id).queue.shuffle_upcoming()
        if count < 2:
            return "В очереди меньше двух треков, перемешивать нечего."
        return f"🔀 Очередь перемешана, треков: {count}."

    def apply_volume(self, guild_id: int, percent: int) -> int:
        """Save volume and apply it to the current PCM source when one is playing."""

        saved = self.services.store.set_player_volume(guild_id, percent)
        guild = self.bot.get_guild(guild_id)
        voice = None if guild is None else guild.voice_client
        source = getattr(voice, "source", None)
        if isinstance(source, discord.PCMVolumeTransformer):
            source.volume = volume_factor(saved)
        return saved

    async def refresh_player_panel(self, guild_id: int) -> None:
        session = self._sessions.get(guild_id)
        message = None if session is None else session.panel_message
        edit = getattr(message, "edit", None)
        view = getattr(message, "view", None)
        if not callable(edit) or view is None:
            return
        refresh = getattr(view, "refresh_from_voice", None)
        if not callable(refresh):
            return
        try:
            await refresh(message)
        except Exception as exc:
            log_failure("Player panel refresh", exc)

    def _arm_idle(self, ctx: commands.Context[Any], session: GuildPlayback) -> None:
        guild_id = 0 if ctx.guild is None else ctx.guild.id
        voice = ctx.voice_client
        self._arm_idle_guild(guild_id, session, voice)

    def _arm_idle_guild(self, guild_id: int, session: GuildPlayback, voice: Any) -> None:
        self._cancel_idle(session)
        if voice is None:
            return
        session.idle_task = asyncio.create_task(self._idle_disconnect(guild_id, session, voice))

    def _cancel_idle(self, session: GuildPlayback) -> None:
        task = session.idle_task
        session.idle_task = None
        if task is not None and not task.done():
            task.cancel()

    async def _idle_disconnect(self, guild_id: int, session: GuildPlayback, voice: Any) -> None:
        try:
            await asyncio.sleep(IDLE_DISCONNECT_SECONDS)
        except asyncio.CancelledError:
            return
        if session.radio or not session.queue.is_idle():
            return
        if _voice_busy(voice):
            return
        if not _is_voice_client(voice) or not voice.is_connected():
            return
        session.generation += 1
        try:
            await voice.disconnect(force=False)
        except Exception as exc:
            log_failure("Idle voice disconnect", exc)
            return
        channel = self._announce_channel(session)
        if channel is not None:
            try:
                await channel.send("Отключился: очередь пуста и две минуты ничего не играло.")
            except Exception as exc:
                log_failure("Idle disconnect notice", exc)
        logger.info("Left voice after idle guild=%s", guild_id)

    def _announce_channel(self, session: GuildPlayback) -> Any:
        if session.announce_channel_id is None:
            return None
        return self.bot.get_channel(session.announce_channel_id)


def _is_voice_client(voice: object) -> TypeGuard[discord.VoiceClient]:
    return isinstance(voice, discord.VoiceClient) or (
        voice is not None
        and hasattr(voice, "play")
        and hasattr(voice, "stop")
        and hasattr(voice, "is_playing")
        and hasattr(voice, "is_connected")
        and hasattr(voice, "disconnect")
    )


def _voice_busy(voice: Any) -> bool:
    return bool(getattr(voice, "is_playing", lambda: False)() or getattr(voice, "is_paused", lambda: False)())


def _now_playing_embed(title: str, *, queued: int, volume: int) -> discord.Embed:
    embed = discord.Embed(title="🎵 Сейчас играет", description=title, color=0x00FF00)
    commands_text = "`!плеер` — панель\n`!пропустить` — следующий\n`!очередь` — список"
    embed.add_field(name="Команды", value=commands_text, inline=True)
    embed.add_field(name="Громкость", value=f"{volume}%", inline=True)
    if queued:
        embed.add_field(name="В очереди", value=str(queued), inline=True)
    return embed


def _with_volume(source: discord.AudioSource, percent: int) -> discord.AudioSource:
    """PCM sources can change loudness. Opus radio stays at the stream level."""

    if source.is_opus():
        return source
    return discord.PCMVolumeTransformer(source, volume=volume_factor(percent))


def _queued_reply(collected: CollectedTracks, added: int, dropped: int, queue: TrackQueue) -> str:
    if added == 1 and collected.truncated == 0 and dropped == 0:
        title = collected.tracks[0].title
        return f"➕ Добавил в очередь: **{title}**. В очереди: {len(queue.upcoming)}."
    note = _collect_note(collected, added, dropped)
    prefix = f"➕ Добавил в очередь треков: {added}. В очереди: {len(queue.upcoming)}."
    return prefix if not note else f"{prefix} {note}"


def _collect_note(collected: CollectedTracks, added: int, dropped: int) -> str:
    parts: list[str] = []
    if collected.truncated:
        parts.append(f"В плейлисте больше {added} доступных треков, лишние не брал.")
    if dropped:
        parts.append(f"Не поместилось в очередь: {dropped}.")
    return " ".join(parts)


def _render_queue(session: GuildPlayback) -> str:
    if session.radio:
        return "📻 Сейчас играет радио. Музыкальная очередь пуста."
    current = session.queue.current
    upcoming = session.queue.upcoming
    if current is None and not upcoming:
        return "Очередь пуста."
    lines: list[str] = []
    if current is not None:
        lines.append(f"Сейчас: **{current.title}**")
    if not upcoming:
        lines.append("Дальше ничего нет.")
        return "\n".join(lines)
    lines.append("Далее:")
    shown = upcoming[:QUEUE_PAGE_SIZE]
    for index, track in enumerate(shown, start=1):
        lines.append(f"{index}. {track.title}")
    hidden = len(upcoming) - len(shown)
    if hidden:
        lines.append(f"И ещё {hidden}.")
    return "\n".join(lines)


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
