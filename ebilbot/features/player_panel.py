"""Music-player panel: playback buttons and volume, separate from admin settings."""

from __future__ import annotations

import logging
from typing import Any

import discord
from discord.ext import commands

from ebilbot.command_guard import guard_interaction
from ebilbot.domain.player import (
    CONTROL_LOUDER,
    CONTROL_NEXT_STATION,
    CONTROL_PAUSE,
    CONTROL_PREVIOUS_STATION,
    CONTROL_QUEUE,
    CONTROL_QUIETER,
    CONTROL_RESUME,
    CONTROL_SHUFFLE,
    CONTROL_SKIP,
    CONTROL_STATION,
    CONTROL_STOP,
    VOLUME_STEP,
    PlayerSnapshot,
    parse_volume,
    player_buttons,
    render_player_panel,
    step_volume,
    volume_reply,
)
from ebilbot.domain.radio import OPUS_RECORD, SELECTABLE, STATION_INDEX, adjacent_station
from ebilbot.features.voice import VoiceFeature, _render_queue
from ebilbot.registry import Feature, registry

logger = logging.getLogger(__name__)

_PANEL_SECONDS = 900
_STYLES = {
    "primary": discord.ButtonStyle.primary,
    "success": discord.ButtonStyle.success,
    "danger": discord.ButtonStyle.danger,
    "secondary": discord.ButtonStyle.secondary,
}


@registry.feature
class PlayerPanelFeature(Feature):
    title = "🎚️ Плеер"
    order = 51

    async def cog_check(self, ctx: commands.Context[Any]) -> bool:
        if ctx.guild is None:
            return True
        chosen = self.services.store.radio_channel(ctx.guild.id)
        if chosen is None or ctx.channel.id == chosen:
            return True
        await ctx.reply(f"Голосовые команды доступны в <#{chosen}>.")
        return False

    @commands.command(name="плеер", aliases=["player"], brief="панель управления музыкой и громкостью")
    @commands.guild_only()
    async def player(self, ctx: commands.Context[Any]) -> None:
        assert ctx.guild is not None
        voice_cog = _voice_cog(self.bot)
        if voice_cog is None:
            await ctx.reply("❌ Плеер сейчас недоступен.")
            return
        await show_player_panel(ctx, voice_cog)

    @commands.command(name="громкость", aliases=["volume"], brief="показать или задать громкость плеера")
    @commands.guild_only()
    async def volume(self, ctx: commands.Context[Any], level: str | None = None) -> None:
        assert ctx.guild is not None
        if level is None:
            await ctx.reply(volume_reply(self.services.store.player_volume(ctx.guild.id)))
            return
        parsed = parse_volume(level)
        if isinstance(parsed, str):
            await ctx.reply(parsed)
            return
        voice_cog = _voice_cog(self.bot)
        saved = (
            self.services.store.set_player_volume(ctx.guild.id, parsed)
            if voice_cog is None
            else voice_cog.apply_volume(ctx.guild.id, parsed)
        )
        await ctx.reply(volume_reply(saved))
        if voice_cog is not None:
            await voice_cog.refresh_player_panel(ctx.guild.id)


async def show_player_panel(
    ctx: commands.Context[Any],
    voice_cog: VoiceFeature,
    status: discord.Message | None = None,
    *,
    notice: str | None = None,
) -> None:
    assert ctx.guild is not None
    session = voice_cog.session_for(ctx.guild.id)
    async with session.panel_lock:
        view = PlayerPanel(voice_cog, ctx.guild)
        embed = _embed(render_player_panel(view.snapshot(), notice=notice))
        # A progress message may already have an auto-delete timer. Send the controls
        # on a fresh message so the bot sees them on MESSAGE_CREATE, not just EDIT.
        view.message = await ctx.reply(embed=embed, view=view, mention_author=False)
        previous, session.panel = session.panel, view
        if previous is not None:
            await previous.retire()
    if status is not None:
        try:
            await status.delete()
        except discord.HTTPException:
            logger.debug("Could not remove playback progress guild=%s", ctx.guild.id)


class PlayerPanel(discord.ui.View):
    def __init__(self, voice_cog: VoiceFeature, guild: discord.Guild) -> None:
        super().__init__(timeout=_PANEL_SECONDS)
        self.voice_cog = voice_cog
        self.services = voice_cog.services
        self.guild = guild
        self.guild_id = guild.id
        self.message: discord.Message | None = None
        self.rebuild()

    def rebuild(self) -> None:
        self.clear_items()
        snapshot = self.snapshot()
        active = snapshot.radio or snapshot.title or snapshot.queued or snapshot.playing or snapshot.paused
        self.timeout = None if active else _PANEL_SECONDS
        for spec in player_buttons(snapshot):
            self.add_item(PlayerButton(spec.custom_id, spec.label, spec.style, spec.row, spec.emoji))
        if snapshot.radio:
            self.add_item(StationSelect(snapshot.title))

    def snapshot(self) -> PlayerSnapshot:
        return snapshot_for(self.services.store, self.voice_cog, self.guild)

    async def on_timeout(self) -> None:
        if self.timeout is not None:
            await self.retire()

    async def retire(self) -> None:
        self.stop()
        session = self.voice_cog.session_for(self.guild_id)
        if session.panel is self:
            session.panel = None
        if self.message is not None:
            try:
                await self.message.delete()
            except discord.HTTPException:
                logger.info("Could not delete old player panel guild=%s", self.guild_id)
            self.message = None

    @guard_interaction
    async def handle(
        self, interaction: discord.Interaction[Any], custom_id: str, station_key: str = ""
    ) -> None:
        blocked = _guard(interaction, self.guild_id, self.services)
        if blocked is not None:
            await interaction.response.send_message(blocked, ephemeral=True)
            return
        voice_cog = self.voice_cog
        session = voice_cog.session_for(self.guild_id)
        if session.panel is not self:
            await interaction.response.send_message("Эта панель устарела. Откройте `!плеер`.", ephemeral=True)
            return
        guild = interaction.guild
        voice = None if guild is None else guild.voice_client
        if custom_id == CONTROL_QUEUE:
            await interaction.response.send_message(_render_queue(session), ephemeral=True)
            return
        if not _same_voice(interaction, voice):
            await interaction.response.send_message(
                "Зайдите в голосовой канал бота, чтобы управлять плеером.",
                ephemeral=True,
            )
            return
        if custom_id in {CONTROL_STATION, CONTROL_PREVIOUS_STATION, CONTROL_NEXT_STATION}:
            current = session.radio
            if current is None or (current not in SELECTABLE and current != OPUS_RECORD):
                await interaction.response.send_message("Сначала включите радио.", ephemeral=True)
                return
            if custom_id == CONTROL_STATION:
                station = STATION_INDEX.get(station_key)
                if station is None:
                    await interaction.response.send_message("Станция не найдена.", ephemeral=True)
                    return
            else:
                station = adjacent_station(current, 1 if custom_id == CONTROL_NEXT_STATION else -1)
            await interaction.response.defer()
            # A dead stream shouldn't leave listeners without the previous station or controls.
            choices = (station,) if station == current else (station, current)
            notice = await voice_cog.tune_radio(self.guild_id, voice, choices)
            if notice is None and session.radio != station:
                notice = f"Не удалось включить {station.name}. Вернулся к {current.name}."
            await self._redraw(interaction, notice)
            return
        if custom_id == CONTROL_SKIP:
            await interaction.response.defer()
            notice = await voice_cog.skip_current(self.guild_id, voice)
            await self._redraw(interaction, notice)
            return
        if custom_id == CONTROL_PAUSE:
            notice = voice_cog.pause_current(voice)
        elif custom_id == CONTROL_RESUME:
            notice = voice_cog.resume_current(voice)
        elif custom_id == CONTROL_STOP:
            notice = voice_cog.stop_current(self.guild_id, voice)
        elif custom_id == CONTROL_SHUFFLE:
            notice = voice_cog.shuffle_current(self.guild_id)
        elif custom_id in {CONTROL_QUIETER, CONTROL_LOUDER}:
            volume = self.services.store.player_volume(self.guild_id)
            delta = VOLUME_STEP if custom_id == CONTROL_LOUDER else -VOLUME_STEP
            saved = voice_cog.apply_volume(self.guild_id, step_volume(volume, delta))
            notice = volume_reply(saved)
        else:
            notice = "Неизвестная кнопка плеера."
        await self._redraw(interaction, notice)

    async def refresh_from_voice(self) -> None:
        if self.message is None:
            return
        self.rebuild()
        text = render_player_panel(self.snapshot())
        await self.message.edit(embed=_embed(text), view=self)

    async def _redraw(self, interaction: discord.Interaction[Any], notice: str | None) -> None:
        if self.is_finished():
            return
        self.rebuild()
        text = render_player_panel(self.snapshot(), notice=notice)
        try:
            if interaction.response.is_done():
                await interaction.edit_original_response(embed=_embed(text), view=self)
            else:
                await interaction.response.edit_message(embed=_embed(text), view=self)
        except discord.HTTPException:
            logger.warning("Player panel update failed guild=%s", self.guild_id, exc_info=True)


class StationSelect(discord.ui.Select[PlayerPanel]):
    def __init__(self, current: str | None) -> None:
        super().__init__(
            custom_id=CONTROL_STATION,
            placeholder="Выбрать радиостанцию",
            row=2,
            options=[
                discord.SelectOption(
                    label=station.name,
                    value=station.key,
                    emoji=station.emoji,
                    description=station.description,
                    default=station.name == current,
                )
                for station in SELECTABLE
            ],
        )

    async def callback(self, interaction: discord.Interaction[Any]) -> None:
        if self.view is not None:
            await self.view.handle(interaction, CONTROL_STATION, self.values[0])


class PlayerButton(discord.ui.Button["PlayerPanel"]):
    def __init__(self, custom_id: str, label: str, style: str, row: int, emoji: str) -> None:
        super().__init__(
            label=label,
            emoji=emoji,
            custom_id=custom_id,
            style=_STYLES.get(style, discord.ButtonStyle.secondary),
            row=row,
        )

    async def callback(self, interaction: discord.Interaction[Any]) -> None:
        view = self.view
        custom_id = self.custom_id
        if isinstance(view, PlayerPanel) and custom_id is not None:
            await view.handle(interaction, custom_id)


def snapshot_for(store: Any, voice_cog: VoiceFeature, guild: Any) -> PlayerSnapshot:
    session = voice_cog.session_for(guild.id)
    voice = getattr(guild, "voice_client", None)
    title = None if session.queue.current is None else session.queue.current.title
    uploader = "" if session.queue.current is None else session.queue.current.uploader
    if session.radio is not None:
        title = session.radio.name
        uploader = ""
    return PlayerSnapshot(
        title=title,
        queued=len(session.queue.upcoming),
        volume=store.player_volume(guild.id),
        paused=bool(getattr(voice, "is_paused", lambda: False)()),
        playing=bool(getattr(voice, "is_playing", lambda: False)()),
        radio=session.radio is not None,
        opus=isinstance(getattr(voice, "source", None), discord.FFmpegOpusAudio),
        uploader=uploader,
    )


def _voice_cog(bot: Any) -> VoiceFeature | None:
    getter = getattr(bot, "get_cog", None)
    if not callable(getter):
        return None
    cog = getter("VoiceFeature")
    return cog if isinstance(cog, VoiceFeature) else None


def _embed(text: Any) -> discord.Embed:
    return discord.Embed(title=text.title, description=text.description, color=0x5865F2)


def _guard(interaction: discord.Interaction[Any], guild_id: int, services: Any) -> str | None:
    if interaction.guild_id != guild_id:
        return "Эта панель открыта на другом сервере."
    chosen = services.store.radio_channel(guild_id)
    channel_id = None if interaction.channel is None else interaction.channel.id
    if channel_id is None or not services.store.allows(guild_id, channel_id):
        return "Команды бота недоступны в этом канале."
    if chosen is not None and channel_id != chosen:
        return f"Голосовые команды доступны в <#{chosen}>."
    return None


def _same_voice(interaction: discord.Interaction[Any], voice: Any) -> bool:
    member = interaction.user
    member_voice = getattr(member, "voice", None)
    member_channel = getattr(member_voice, "channel", None)
    bot_channel = getattr(voice, "channel", None)
    if member_channel is None or bot_channel is None:
        return False
    return getattr(member_channel, "id", None) == getattr(bot_channel, "id", None)
