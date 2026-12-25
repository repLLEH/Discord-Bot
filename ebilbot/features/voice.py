"""Voice-channel join/leave, playback queue, and internet radio."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, TypeGuard

import discord
from discord.ext import commands

from ebilbot.command_guard import log_failure, reply_or_send, safe_edit, safe_reply
from ebilbot.domain.lavalink import UNAVAILABLE
from ebilbot.domain.media import (
    lavalink_identifier,
    lavalink_opens_page,
    parse_media_request,
    track_block_reason,
)
from ebilbot.integrations.lavalink import LoadedTrack
from ebilbot.domain.queue import ALONE_DISCONNECT_SECONDS, IDLE_DISCONNECT_SECONDS, QUEUE_PAGE_SIZE, QueuedTrack, TrackQueue
from ebilbot.domain.radio import (
    DEBUG_STREAM_URL,
    DEBUG_WAIT_SECONDS,
    DFM,
    OPUS_RECORD,
    SELECTABLE,
    TEST_STATIONS,
    TEST_WAIT_SECONDS,
    Station,
    resolve_station,
)
from ebilbot.integrations.media import CollectedTracks, ResolvedTrack
from ebilbot.integrations.playback import (
    voice_busy,
    voice_connected,
    voice_disconnect,
    voice_move,
    voice_pause,
    voice_paused,
    voice_playing,
    voice_resume,
    voice_set_volume,
    voice_stop,
)
from ebilbot.registry import Feature, registry
from ebilbot.services import Services

if TYPE_CHECKING:
    from ebilbot.features.player_panel import PlayerPanel

logger = logging.getLogger(__name__)


@dataclass
class GuildPlayback:
    """Per-guild music queue and the timers that belong to it."""

    queue: TrackQueue = field(default_factory=TrackQueue)
    announce_channel_id: int | None = None
    generation: int = 0
    idle_task: asyncio.Task[None] | None = None
    alone_task: asyncio.Task[None] | None = None
    radio: Station | None = None
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    panel_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    panel: PlayerPanel | None = None


@registry.feature
class VoiceFeature(Feature):
    title = "🎵 Музыка и радио"
    order = 50

    def __init__(self, bot: commands.Bot, services: Services) -> None:
        super().__init__(bot, services)
        self._sessions: dict[int, GuildPlayback] = {}

    async def cog_unload(self) -> None:
        for guild_id, session in self._sessions.items():
            self._persist_queue(guild_id, session)
            self._cancel_idle(session)
            self._cancel_alone(session)
            if session.panel is not None:
                session.panel.stop()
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
            await self._connect_channel(channel)
        except discord.ClientException as exc:
            log_failure("Voice connect", exc)
            await safe_reply(ctx, f"❌ Ошибка подключения: {exc}", command_name="join")
            return
        session = self._session(ctx)
        session.announce_channel_id = ctx.channel.id
        voice = None if ctx.guild is None else ctx.guild.voice_client
        if ctx.guild is not None and _is_voice_client(voice) and not session.queue.is_idle():
            async with session.lock:
                await self._resume_saved_locked(ctx.guild.id, voice, session)
            await self.refresh_player_panel(ctx.guild.id)
        else:
            self._arm_idle(ctx, session)
        await ctx.reply(f"✅ Подключился к каналу **{channel.name}**")

    @commands.command(name="leave", aliases=["отключиться"], brief="выйти из голосового канала")
    @commands.guild_only()
    async def leave(self, ctx: commands.Context[Any]) -> None:
        voice = ctx.voice_client
        if voice is None:
            await ctx.reply("❌ Я не подключен к голосовому каналу")
            return
        guild_id = 0 if ctx.guild is None else ctx.guild.id
        await self._disconnect_session(self._session(ctx), voice, guild_id)
        await ctx.reply("✅ Отключился от голосового канала")

    @commands.Cog.listener()
    async def on_voice_state_update(
        self, member: discord.Member, before: discord.VoiceState, after: discord.VoiceState
    ) -> None:
        del before, after
        guild = member.guild
        voice = guild.voice_client
        session = self._sessions.get(guild.id)
        if not _is_voice_client(voice) or not voice_connected(voice):
            if session is not None:
                self._cancel_alone(session)
                self._persist_queue(guild.id, session)
            return
        session = self.session_for(guild.id)
        if _has_listeners(voice):
            self._cancel_alone(session)
        elif session.alone_task is None or session.alone_task.done():
            session.alone_task = asyncio.create_task(self._alone_disconnect(guild.id, session, voice))

    async def _alone_disconnect(self, guild_id: int, session: GuildPlayback, voice: discord.VoiceClient) -> None:
        try:
            # Someone briefly reconnecting or switching channels should not stop the music.
            await asyncio.sleep(ALONE_DISCONNECT_SECONDS)
        except asyncio.CancelledError:
            return
        session.alone_task = None
        if not voice_connected(voice) or _has_listeners(voice):
            return
        try:
            await self._disconnect_session(session, voice, guild_id)
        except Exception as exc:
            log_failure("Empty voice disconnect", exc)
            return
        channel = self._announce_channel(session)
        if channel is not None:
            try:
                await channel.send("Отключился: в голосовом канале никого не осталось.")
            except Exception as exc:
                log_failure("Empty voice notice", exc)
        logger.info("Left empty voice channel guild=%s", guild_id)

    async def _disconnect_session(self, session: GuildPlayback, voice: Any, guild_id: int) -> None:
        self._cancel_idle(session)
        self._cancel_alone(session)
        session.generation += 1
        session.radio = None
        self._persist_queue(guild_id, session)
        if session.panel is not None:
            await session.panel.retire()
        await voice_disconnect(voice)

    def _cancel_alone(self, session: GuildPlayback) -> None:
        task = session.alone_task
        session.alone_task = None
        if task is not None and not task.done() and task is not asyncio.current_task():
            task.cancel()

    @commands.command(name="stop", aliases=["стоп"], brief="остановить звук и очистить очередь")
    @commands.guild_only()
    async def stop(self, ctx: commands.Context[Any]) -> None:
        assert ctx.guild is not None
        await ctx.reply(await self.stop_current(ctx.guild.id, ctx.voice_client))
        await self.refresh_player_panel(ctx.guild.id)

    @commands.command(name="play", aliases=["играть", "музыка"], brief="включить трек или добавить его в очередь")
    @commands.guild_only()
    async def play(self, ctx: commands.Context[Any], *, query: str) -> None:
        parsed = parse_media_request(query)
        if isinstance(parsed, str):
            await ctx.reply(parsed)
            return
        voice = await self._ensure_voice(ctx)
        if voice is None or ctx.guild is None:
            return
        status = await ctx.send("🔄 Ищу аудио...")
        self._hold_progress(status)
        try:
            collected = await self.services.media.collect(parsed)
            if isinstance(collected, str):
                await safe_edit(status, content=f"❌ {collected}")
                if not voice_busy(voice) and self._session(ctx).queue.is_idle():
                    self._arm_idle(ctx, self._session(ctx))
                return
            prepared = await self._prepare_collected(collected)
            if isinstance(prepared, str):
                await safe_edit(status, content=f"❌ {prepared}")
                if not voice_busy(voice) and self._session(ctx).queue.is_idle():
                    self._arm_idle(ctx, self._session(ctx))
                return
            collected = prepared
            session = self._session(ctx)
            session.announce_channel_id = ctx.channel.id
            async with session.lock:
                if session.radio:
                    await self._halt(voice)
                    session.radio = None
                    session.queue.clear_all()
                    self._persist_queue(ctx.guild.id, session)
                busy = voice_busy(voice)
                added, dropped = session.queue.enqueue(collected.tracks)
                self._persist_queue(ctx.guild.id, session)
                if added == 0:
                    await safe_edit(status, content="❌ Очередь заполнена, больше треков не добавляю.")
                    return
                if busy:
                    notice = _queued_reply(collected, added, dropped, session.queue)
                    await self._show_panel(ctx, status, notice=notice)
                    return
                started = await self._start_or_advance_locked(ctx.guild.id, voice, session)
            if started is None:
                await safe_edit(status, content="❌ Не удалось начать ни один трек из этого запроса.")
                self._arm_idle(ctx, session)
                await self.refresh_player_panel(ctx.guild.id)
                return
            if isinstance(started, str):
                await safe_edit(status, content=f"❌ {started}")
                self._arm_idle(ctx, session)
                await self.refresh_player_panel(ctx.guild.id)
                return
            extra = _collect_note(collected, added, dropped)
            await self._show_panel(ctx, status, notice=extra)
        finally:
            self._release_progress(status)

    @commands.command(name="очередь", aliases=["queue"], brief="очередь [страница]")
    @commands.guild_only()
    async def show_queue(self, ctx: commands.Context[Any], page: int = 1) -> None:
        session = self._session(ctx)
        await ctx.reply(_render_queue(session, page), allowed_mentions=discord.AllowedMentions.none())

    @commands.command(name="пропустить", aliases=["skip", "скип"], brief="пропустить текущий трек")
    @commands.guild_only()
    async def skip(self, ctx: commands.Context[Any]) -> None:
        assert ctx.guild is not None
        notice = await self.skip_current(ctx.guild.id, ctx.voice_client)
        if self._session(ctx).queue.current is None or notice.startswith("❌"):
            await ctx.reply(notice, allowed_mentions=discord.AllowedMentions.none())
        await self.refresh_player_panel(ctx.guild.id)

    @commands.command(name="убрать", aliases=["remove"], brief="убрать трек из очереди по номеру")
    @commands.guild_only()
    async def remove_queued(self, ctx: commands.Context[Any], position: int) -> None:
        session = self._session(ctx)
        removed = session.queue.remove_upcoming(position)
        if removed is None:
            await ctx.reply("❌ В очереди нет трека с таким номером. Номера показывает `!очередь`.")
            return
        self._persist_queue(0 if ctx.guild is None else ctx.guild.id, session)
        await ctx.reply(f"🗑️ Убрал из очереди: **{removed.label()}**")
        await self.refresh_player_panel(ctx.guild.id if ctx.guild else 0)

    @commands.command(name="очистить", aliases=["clear"], brief="очистить очередь, текущий трек не трогать")
    @commands.guild_only()
    async def clear_queue(self, ctx: commands.Context[Any]) -> None:
        session = self._session(ctx)
        removed = session.queue.clear_upcoming()
        if removed == 0:
            await ctx.reply("Очередь уже пуста.")
            return
        self._persist_queue(0 if ctx.guild is None else ctx.guild.id, session)
        await ctx.reply(f"🧹 Очередь очищена, убрано треков: {removed}.")
        await self.refresh_player_panel(ctx.guild.id if ctx.guild else 0)

    @commands.command(name="перемешать", aliases=["shuffle"], brief="перемешать очередь")
    @commands.guild_only()
    async def shuffle_queue(self, ctx: commands.Context[Any]) -> None:
        session = self._session(ctx)
        count = session.queue.shuffle_upcoming()
        if count < 2:
            await ctx.reply("В очереди меньше двух треков, перемешивать нечего.")
            return
        self._persist_queue(0 if ctx.guild is None else ctx.guild.id, session)
        await ctx.reply(f"🔀 Очередь перемешана, треков: {count}.")

    @commands.command(name="сейчас", aliases=["now", "np"], brief="показать, что играет сейчас")
    @commands.guild_only()
    async def now_playing(self, ctx: commands.Context[Any]) -> None:
        session = self._session(ctx)
        if not session.radio and session.queue.is_idle():
            await ctx.reply("❌ Сейчас ничего не играет.")
            return
        await self._show_panel(ctx)

    @commands.command(name="пауза", aliases=["pause"], brief="поставить текущий трек на паузу")
    @commands.guild_only()
    async def pause(self, ctx: commands.Context[Any]) -> None:
        await ctx.reply(await self.pause_current(ctx.voice_client))
        await self.refresh_player_panel(0 if ctx.guild is None else ctx.guild.id)

    @commands.command(name="продолжить", aliases=["resume"], brief="продолжить трек после паузы")
    @commands.guild_only()
    async def resume(self, ctx: commands.Context[Any]) -> None:
        await ctx.reply(await self.resume_current(ctx.voice_client))
        await self.refresh_player_panel(0 if ctx.guild is None else ctx.guild.id)

    @commands.command(name="radio", aliases=["радио"], brief="радио по настройкам сервера или названию станции")
    @commands.guild_only()
    async def radio(self, ctx: commands.Context[Any], *, station_name: str | None = None) -> None:
        assert ctx.guild is not None
        if station_name:
            await self._play_named_station(ctx, station_name)
        else:
            await self._start_radio(ctx, self.services.store.radio_rotation(ctx.guild.id))

    @commands.command(name="radio_simple", aliases=["радио_простое"], brief="включить DFM без перебора станций")
    @commands.guild_only()
    async def radio_simple(self, ctx: commands.Context[Any]) -> None:
        await self._start_radio(ctx, (DFM,))

    @commands.command(name="radio_select", aliases=["радио_выбор"], brief="список станций или запуск одной из них")
    @commands.guild_only()
    async def radio_select(self, ctx: commands.Context[Any], *, station_name: str | None = None) -> None:
        if not station_name:
            await ctx.reply(embed=_catalog_embed(self.services.settings.command_prefix))
            return
        await self._play_named_station(ctx, station_name)

    async def _play_named_station(self, ctx: commands.Context[Any], station_name: str) -> None:
        station = resolve_station(station_name)
        if station is None:
            prefix = self.services.settings.command_prefix
            await ctx.reply(f"❌ Станция не найдена. Список станций: `{prefix}радио_выбор`.")
            return
        await self._start_radio(ctx, (station,))

    @commands.command(name="radio_fix", aliases=["радио_фикс"], brief="включить Radio Record")
    @commands.guild_only()
    async def radio_fix(self, ctx: commands.Context[Any]) -> None:
        await self._start_radio(ctx, (OPUS_RECORD,))

    async def _start_radio(self, ctx: commands.Context[Any], stations: tuple[Station, ...]) -> None:
        assert ctx.guild is not None
        voice = await self._ensure_voice(ctx)
        if voice is None:
            return
        status = await ctx.send(f"🔄 Подключаюсь к **{stations[0].name}**...")
        self._hold_progress(status)
        try:
            self._session(ctx).announce_channel_id = ctx.channel.id
            error = await self.tune_radio(ctx.guild.id, voice, stations, status=status)
            if error:
                await safe_edit(status, content=error)
                await self.refresh_player_panel(ctx.guild.id)
                return
            await self._show_panel(ctx, status)
        finally:
            self._release_progress(status)

    async def _show_panel(
        self, ctx: commands.Context[Any], status: discord.Message | None = None, *, notice: str | None = None
    ) -> None:
        from ebilbot.features.player_panel import show_player_panel

        await show_player_panel(ctx, self, status, notice=notice)

    @commands.command(name="radio_debug", aliases=["радио_дебуг"], brief="проверить Lavalink и тестовый поток")
    @commands.guild_only()
    async def radio_debug(self, ctx: commands.Context[Any]) -> None:
        voice = await self._ensure_playback(ctx, OPUS_RECORD)
        if voice is None:
            return
        embed = discord.Embed(title="🔧 Диагностика радио", color=0x0099FF)
        if self.services.audio.ready():
            embed.add_field(name="✅ Lavalink", value="Аудиосервер доступен", inline=False)
        else:
            embed.add_field(name="❌ Lavalink", value=UNAVAILABLE, inline=False)
        await self._halt(voice)
        progress = await ctx.send("🔄 Тестирую: **Lavalink**")
        self._hold_progress(progress)
        try:
            playing = await self._play_once(voice, DEBUG_STREAM_URL, "Lavalink")
            await asyncio.sleep(DEBUG_WAIT_SECONDS)
            if playing and voice_playing(voice):
                embed.add_field(name="✅ Lavalink", value="Воспроизводится успешно", inline=False)
            else:
                embed.add_field(name="❌ Lavalink", value="Не воспроизводится", inline=False)
            await reply_or_send(ctx, embed=embed)
        finally:
            self._release_progress(progress)
        if not voice_busy(voice):
            session = self._session(ctx)
            session.radio = None
            self._arm_idle(ctx, session)

    @commands.command(name="radio_test", aliases=["радио_тест"], brief="проверить тестовые потоки")
    @commands.guild_only()
    async def radio_test(self, ctx: commands.Context[Any]) -> None:
        voice = await self._ensure_playback(ctx, TEST_STATIONS[0])
        if voice is None:
            return
        embed = discord.Embed(title="🔧 Тест радиостанций", color=0x0099FF)
        for station in TEST_STATIONS:
            self._session(ctx).radio = station
            await self._halt(voice)
            try:
                playing = await self._play_once(voice, station.url, station.name)
                await asyncio.sleep(TEST_WAIT_SECONDS)
                if playing and voice_playing(voice):
                    embed.add_field(name=f"✅ {station.name}", value=f"Работает\n`{station.url}`", inline=False)
                    await voice_stop(voice)
                else:
                    embed.add_field(name=f"❌ {station.name}", value=f"Не работает\n`{station.url}`", inline=False)
            except Exception as exc:
                log_failure(f"Radio test {station.name}", exc)
                embed.add_field(
                    name=f"❌ {station.name}",
                    value=f"Ошибка: {str(exc)[:100]}\n`{station.url}`",
                    inline=False,
                )
        await reply_or_send(ctx, embed=embed)
        if not voice_busy(voice):
            session = self._session(ctx)
            session.radio = None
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
                voice = await self._connect_channel(channel)
            except discord.ClientException as exc:
                log_failure("Voice connect", exc)
                await safe_reply(ctx, f"❌ Ошибка подключения: {exc}", command_name="play")
                return None
        if not _is_voice_client(voice):
            await ctx.reply("❌ Голосовое соединение ещё не готово. Повторите команду.")
            return None
        if voice.channel is not channel:
            await voice_move(voice, channel)
        if not voice_connected(voice):
            await ctx.reply("❌ Голосовое соединение ещё не готово. Повторите команду.")
            return None
        blocked = _voice_block_reason(ctx, channel)
        if blocked is not None:
            await ctx.reply(blocked)
            return None
        self._cancel_idle(self._session(ctx))
        return voice

    async def _ensure_playback(self, ctx: commands.Context[Any], station: Station) -> Any:
        voice = await self._ensure_voice(ctx)
        if voice is None:
            return None
        session = self._session(ctx)
        session.generation += 1
        session.queue.clear_all()
        session.radio = station
        session.announce_channel_id = ctx.channel.id
        self._persist_queue(0 if ctx.guild is None else ctx.guild.id, session)
        await self._halt(voice)
        return voice

    async def _connect_channel(self, channel: discord.VoiceChannel | discord.StageChannel) -> Any:
        if self.services.settings.enable_background_tasks:
            import wavelink

            player = await channel.connect(cls=wavelink.Player, reconnect=True, self_deaf=True)
            player.autoplay = wavelink.AutoPlayMode.disabled
            return player
        return await channel.connect(reconnect=True, self_deaf=True)

    async def _halt(self, voice: Any) -> None:
        if voice_busy(voice):
            await voice_stop(voice)
            await asyncio.sleep(self.services.settings.radio_stop_seconds)

    async def tune_radio(
        self,
        guild_id: int,
        voice: Any,
        stations: tuple[Station, ...],
        *,
        status: discord.Message | None = None,
    ) -> str | None:
        """A command starts radio; a panel may only retune an existing radio session."""
        session = self.session_for(guild_id)
        if session.lock.locked():
            return "Подождите, пока закончится переключение."
        if status is None and session.radio is None:
            return "Радио уже выключено."
        async with session.lock:
            self._cancel_idle(session)
            session.generation += 1
            generation = session.generation
            session.queue.clear_all()
            self._persist_queue(guild_id, session)
            for i, station in enumerate(stations):
                session.radio = station
                if i and status is not None:
                    await safe_edit(status, content=f"🔄 Пробую **{station.name}**...")
                await self._halt(voice)
                if generation != session.generation:
                    return "Переключение отменено."
                playing = await self._play_once(voice, station.url, station.name)
                if generation != session.generation:
                    return "Переключение отменено."
                if playing:
                    return None
            session.radio = None
            self._arm_idle_guild(guild_id, session, voice)
            if len(stations) == 1:
                return f"❌ Не удалось подключиться к **{stations[0].name}**. Попробуйте другую станцию."
            return "❌ Станции не заиграли. Проверьте Lavalink и доступ к потокам."

    async def _play_once(self, voice: Any, url: str, label: str) -> bool:
        try:
            if not self.services.audio.ready():
                return False
            loaded = await self.services.audio.load(url)
            if isinstance(loaded, str):
                logger.warning("Radio load failed for %s", label)
                return False
            guild = getattr(voice, "guild", None)
            guild_id = 0 if guild is None else int(getattr(guild, "id", 0) or 0)
            await self.services.audio.play(voice, loaded, self.services.store.player_volume(guild_id))
            await asyncio.sleep(self.services.settings.radio_stabilize_seconds)
            return voice_busy(voice) and voice_connected(voice)
        except Exception as exc:
            log_failure(f"Playback {label}", exc)
            if voice_playing(voice):
                await voice_stop(voice)
            return False

    async def _on_radio_end(self, guild_id: int, generation: int) -> None:
        session = self._sessions.get(guild_id)
        if session is None:
            return
        async with session.lock:
            guild = self.bot.get_guild(guild_id)
            voice = None if guild is None else guild.voice_client
            # A failed attempt can be followed by another stream in the same rotation.
            if generation != session.generation or not session.radio or voice_busy(voice):
                return
            session.radio = None
            self._arm_idle_guild(guild_id, session, voice)
        await self.refresh_player_panel(guild_id)

    @commands.Cog.listener()
    async def on_wavelink_track_end(self, payload: Any) -> None:
        player = getattr(payload, "player", None)
        guild = None if player is None else getattr(player, "guild", None)
        if guild is None:
            return
        reason = str(getattr(payload, "reason", "") or "")
        if reason not in {"finished", "loadFailed"}:
            return
        session = self._sessions.get(guild.id)
        if session is None:
            return
        if session.radio:
            await self._on_radio_end(guild.id, session.generation)
            return
        await self._on_music_end(guild.id, session.generation)

    async def _on_music_end(self, guild_id: int, generation: int) -> None:
        session = self._sessions.get(guild_id)
        if session is None or session.generation != generation or session.radio:
            return
        guild = self.bot.get_guild(guild_id)
        voice = None if guild is None else guild.voice_client
        if not _is_voice_client(voice):
            self._persist_queue(guild_id, session)
            await self.refresh_player_panel(guild_id)
            return
        async with session.lock:
            if session.generation != generation:
                return
            started = await self._advance_locked(guild_id, voice, session)
        if not isinstance(started, QueuedTrack):
            self._arm_idle_guild(guild_id, session, voice)
        await self.refresh_player_panel(guild_id)
        if isinstance(started, str):
            channel = self._announce_channel(session)
            if channel is not None:
                await channel.send(f"❌ {started}")

    async def _advance_locked(
        self,
        guild_id: int,
        voice: discord.VoiceClient,
        session: GuildPlayback,
    ) -> QueuedTrack | str | None:
        last_failure: str | None = None
        try:
            while True:
                nxt = session.queue.pop_next()
                if nxt is None:
                    return last_failure
                resolved = await self._playback_track(nxt)
                if session.queue.current is not nxt:
                    return "Запуск отменён."
                if isinstance(resolved, str):
                    logger.warning("Queued track lookup failed")
                    last_failure = resolved
                    continue
                started = await self._play_resolved(voice, resolved, guild_id, session)
                if session.queue.current is not nxt:
                    return "Запуск отменён."
                if not isinstance(started, str):
                    session.queue.start(_started_track(nxt, resolved, started))
                    return session.queue.current
                last_failure = started
                logger.warning("Queued track did not start")
        finally:
            self._persist_queue(guild_id, session)

    async def _play_resolved(
        self,
        voice: discord.VoiceClient,
        track: ResolvedTrack,
        guild_id: int,
        session: GuildPlayback,
    ) -> LoadedTrack | str | None:
        generation = session.generation
        await self._halt(voice)
        if session.generation != generation:
            return "Запуск отменён."
        session.generation += 1
        generation = session.generation
        try:
            if not self.services.audio.ready():
                return UNAVAILABLE
            loaded = await self.services.audio.load(lavalink_identifier(track.page_url, track.stream_url))
            if session.generation != generation:
                return "Запуск отменён."
            if isinstance(loaded, str):
                return loaded
            blocked = _loaded_block_reason(loaded)
            if blocked is not None:
                return blocked
            await self.services.audio.play(voice, loaded, self.services.store.player_volume(guild_id))
            if self.services.settings.radio_stabilize_seconds <= 0:
                self._cancel_idle(session)
                return loaded
            limit = max(self.services.settings.radio_stabilize_seconds, 12.0)
            waited = 0.0
            while waited < limit:
                await asyncio.sleep(0.5)
                waited += 0.5
                if generation != session.generation:
                    return "Запуск отменён."
                if voice_paused(voice):
                    break
                if not voice_connected(voice):
                    break
                if not voice_playing(voice) and waited >= self.services.settings.radio_stabilize_seconds:
                    break
            if voice_busy(voice) and voice_connected(voice):
                self._cancel_idle(session)
                return loaded
            return "Поток нашёлся, но воспроизведение не началось. Проверьте Lavalink и журнал бота."
        except Exception as exc:
            log_failure("Media playback", exc)
            return f"Не удалось начать воспроизведение: {exc.__class__.__name__}"

    def _hold_progress(self, message: Any) -> None:
        hold = getattr(self.bot, "hold_cleanup", None)
        if callable(hold):
            hold(message)

    def _release_progress(self, message: Any) -> None:
        release = getattr(self.bot, "release_cleanup", None)
        if callable(release):
            release(message)

    def _session(self, ctx: commands.Context[Any]) -> GuildPlayback:
        guild_id = 0 if ctx.guild is None else ctx.guild.id
        return self.session_for(guild_id)

    def session_for(self, guild_id: int) -> GuildPlayback:
        session = self._sessions.get(guild_id)
        if session is None:
            session = GuildPlayback()
            current, upcoming = self.services.store.playback_queue(guild_id)
            session.queue.current = current
            session.queue.upcoming = upcoming
            self._sessions[guild_id] = session
        return session

    def _persist_queue(self, guild_id: int, session: GuildPlayback) -> None:
        if guild_id <= 0:
            return
        self.services.store.set_playback_queue(guild_id, session.queue.current, session.queue.upcoming)

    async def _resume_saved_locked(
        self,
        guild_id: int,
        voice: discord.VoiceClient,
        session: GuildPlayback,
    ) -> QueuedTrack | str | None:
        if session.radio or voice_busy(voice) or session.queue.is_idle():
            return None
        return await self._start_or_advance_locked(guild_id, voice, session)

    async def _start_or_advance_locked(
        self,
        guild_id: int,
        voice: discord.VoiceClient,
        session: GuildPlayback,
    ) -> QueuedTrack | str | None:
        current = session.queue.current
        if current is not None and not voice_busy(voice):
            resolved = await self._playback_track(current)
            if session.queue.current is not current:
                return "Запуск отменён."
            if isinstance(resolved, str):
                session.queue.current = None
                started = await self._advance_locked(guild_id, voice, session)
                return started if started is not None else resolved
            played = await self._play_resolved(voice, resolved, guild_id, session)
            if session.queue.current is not current:
                return "Запуск отменён."
            if not isinstance(played, str):
                session.queue.start(_started_track(current, resolved, played))
                self._persist_queue(guild_id, session)
                return session.queue.current
            session.queue.current = None
            started = await self._advance_locked(guild_id, voice, session)
            return started if started is not None else played
        return await self._advance_locked(guild_id, voice, session)

    async def _playback_track(self, track: QueuedTrack) -> ResolvedTrack | str:
        """Play a saved page through Lavalink. Search already stored the URL."""

        if lavalink_opens_page(track.page_url):
            return ResolvedTrack(track.title, "", track.page_url, track.uploader)
        return "Найденная страница не из разрешённого списка сервисов."

    async def _prepare_collected(self, collected: CollectedTracks) -> CollectedTracks | str:
        """Fill a direct-page title from Lavalink. Search and playlists already have titles."""

        tracks = collected.tracks
        if len(tracks) != 1:
            return collected
        track = tracks[0]
        if track.title != track.page_url or not lavalink_opens_page(track.page_url):
            return collected
        if not self.services.audio.ready():
            return collected
        loaded = await self.services.audio.load(track.page_url)
        if isinstance(loaded, str):
            return collected
        blocked = _loaded_block_reason(loaded)
        if blocked is not None:
            return blocked
        labeled = QueuedTrack(_loaded_title(loaded, track), track.page_url, _loaded_uploader(loaded, track))
        return CollectedTracks((labeled,), collected.truncated)

    async def pause_current(self, voice: Any) -> str:
        if not _is_voice_client(voice) or not voice_playing(voice):
            return "❌ Сейчас ничего не играет."
        await voice_pause(voice)
        return "⏸️ Пауза."

    async def resume_current(self, voice: Any) -> str:
        if not _is_voice_client(voice) or not voice_paused(voice):
            return "❌ Сейчас нет паузы."
        await voice_resume(voice)
        return "▶️ Продолжаю."

    async def stop_current(self, guild_id: int, voice: Any) -> str:
        session = self.session_for(guild_id)
        playing = voice_busy(voice)
        if not playing and session.queue.is_idle() and not session.radio:
            return "❌ Ничего не воспроизводится"
        session.generation += 1
        session.queue.clear_all()
        session.radio = None
        self._persist_queue(guild_id, session)
        if _is_voice_client(voice) and voice_busy(voice):
            await voice_stop(voice)
        self._arm_idle_guild(guild_id, session, voice)
        return "⏹️ Воспроизведение остановлено, очередь очищена"

    async def skip_current(self, guild_id: int, voice: Any) -> str:
        session = self.session_for(guild_id)
        if session.lock.locked():
            return "❌ Подождите, пока закончится переключение."
        if session.radio:
            return "❌ Сейчас играет радио. Остановите его командой `!stop`."
        if session.queue.current is None and not voice_busy(voice):
            return "❌ Сейчас ничего не играет."
        skipped = session.queue.current.label() if session.queue.current is not None else "трек"
        session.generation += 1
        if _is_voice_client(voice) and voice_busy(voice):
            await voice_stop(voice)
        if not _is_voice_client(voice):
            self._persist_queue(guild_id, session)
            return "❌ Я не подключен к голосовому каналу"
        async with session.lock:
            started = await self._advance_locked(guild_id, voice, session)
        if started is None:
            self._arm_idle_guild(guild_id, session, voice)
            return f"⏭️ Пропустил **{skipped}**. Очередь пуста."
        if isinstance(started, str):
            self._arm_idle_guild(guild_id, session, voice)
            return f"❌ {started}"
        return f"⏭️ Сейчас: **{started.label()}**"

    def shuffle_current(self, guild_id: int) -> str:
        session = self.session_for(guild_id)
        count = session.queue.shuffle_upcoming()
        if count < 2:
            return "В очереди меньше двух треков, перемешивать нечего."
        self._persist_queue(guild_id, session)
        return f"🔀 Очередь перемешана, треков: {count}."

    async def apply_volume(self, guild_id: int, percent: int) -> int:
        """Save volume and apply it to the current Lavalink player."""

        saved = self.services.store.set_player_volume(guild_id, percent)
        guild = self.bot.get_guild(guild_id)
        voice = None if guild is None else guild.voice_client
        if voice is not None:
            await voice_set_volume(voice, saved)
        return saved

    async def refresh_player_panel(self, guild_id: int) -> None:
        session = self._sessions.get(guild_id)
        if session is None:
            return
        async with session.panel_lock:
            panel = session.panel
            if panel is not None:
                try:
                    await panel.refresh_from_voice()
                except discord.NotFound:
                    panel.stop()
                    if session.panel is panel:
                        session.panel = None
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
        if voice_busy(voice):
            return
        if not _is_voice_client(voice) or not voice_connected(voice):
            return
        session.generation += 1
        try:
            await voice_disconnect(voice)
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
        and hasattr(voice, "disconnect")
        and (hasattr(voice, "is_playing") or hasattr(voice, "playing"))
        and (hasattr(voice, "is_connected") or hasattr(voice, "connected"))
    )


def _has_listeners(voice: Any) -> bool:
    members = getattr(getattr(voice, "channel", None), "members", ())
    return any(not member.bot for member in members)


def _queued_reply(collected: CollectedTracks, added: int, dropped: int, queue: TrackQueue) -> str:
    if added == 1 and collected.truncated == 0 and dropped == 0:
        title = collected.tracks[0].label()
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


def _render_queue(session: GuildPlayback, page: int = 1) -> str:
    if session.radio:
        return "📻 Сейчас играет радио. Музыкальная очередь пуста."
    current = session.queue.current
    upcoming = session.queue.upcoming
    if current is None and not upcoming:
        return "Очередь пуста."
    lines: list[str] = []
    if current is not None:
        lines.append(f"Сейчас: **{current.label()[:100]}**")
    if not upcoming:
        lines.append("Дальше ничего нет.")
        return "\n".join(lines)
    pages = (len(upcoming) + QUEUE_PAGE_SIZE - 1) // QUEUE_PAGE_SIZE
    if not 1 <= page <= pages:
        return f"Укажите страницу от 1 до {pages}."
    lines.append(f"Далее: {len(upcoming)}. Страница {page} из {pages}.")
    start = (page - 1) * QUEUE_PAGE_SIZE
    for index, track in enumerate(upcoming[start:start + QUEUE_PAGE_SIZE], start=start + 1):
        lines.append(f"{index}. {track.label()[:100]}")
    if page < pages:
        lines.append(f"Дальше: `!очередь {page + 1}`")
    return "\n".join(lines)


def _started_track(
    queued: QueuedTrack,
    resolved: ResolvedTrack,
    loaded: LoadedTrack | str | None,
) -> QueuedTrack:
    title = resolved.title or queued.title
    uploader = resolved.uploader or queued.uploader
    if isinstance(loaded, LoadedTrack):
        title = _loaded_title(loaded, QueuedTrack(title, queued.page_url, uploader))
        uploader = _loaded_uploader(loaded, QueuedTrack(title, queued.page_url, uploader))
    return QueuedTrack(title, queued.page_url, uploader)


def _loaded_title(loaded: LoadedTrack, track: QueuedTrack) -> str:
    title = loaded.title.strip()
    if title and title not in {loaded.identifier, track.page_url}:
        return title
    if track.title and track.title != track.page_url:
        return track.title
    return title or track.title or "Без названия"


def _loaded_uploader(loaded: LoadedTrack, track: QueuedTrack) -> str:
    author = getattr(loaded.playable, "author", None)
    if isinstance(author, str) and author.strip():
        return author.strip()
    return track.uploader


def _loaded_block_reason(loaded: LoadedTrack) -> str | None:
    playable = loaded.playable
    live = bool(getattr(playable, "is_stream", False))
    raw_length = getattr(playable, "length", None)
    duration: float | None = None
    if isinstance(raw_length, (int, float)) and not isinstance(raw_length, bool) and raw_length > 0:
        duration = float(raw_length) / 1000.0
    return track_block_reason(live=live, duration=duration)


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


def _catalog_embed(prefix: str) -> discord.Embed:
    embed = discord.Embed(
        title="📻 Доступные радиостанции",
        description=f"Введите `{prefix}радио <название>` или используйте короткую команду из списка.",
        color=0x0099FF,
    )
    for station in SELECTABLE:
        embed.add_field(
            name=f"{station.emoji} {station.name}",
            value=f"`{prefix}радио {station.key}`\n{station.description}",
            inline=True,
        )
    embed.set_footer(text=f"Настройка станций для администратора: {prefix}панель радио")
    return embed
