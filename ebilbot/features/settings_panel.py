"""Admin settings panel: buttons and selects over the JSON state."""

from __future__ import annotations

import logging
from collections.abc import Iterable
from typing import Any

import discord
from discord.ext import commands

from ebilbot.command_guard import guard_interaction
from ebilbot.domain.panel import (
    CONTROL_SECTION,
    CONTROL_STARBOARD_CHANNEL,
    CONTROL_STARBOARD_EMOJI,
    CONTROL_STARBOARD_THRESHOLD,
    CONTROL_TWITCH_ADD,
    CONTROL_TWITCH_DESTINATION,
    CONTROL_TWITCH_MESSAGE,
    PANEL_FOOTER,
    ControlSpec,
    apply_control,
    apply_twitch_add,
    apply_twitch_message,
    controls_for,
    normalize_section,
    panel_interaction_allowed,
    render_panel,
    take_snapshot,
    twitch_add_blockers,
)
from ebilbot.domain.twitch import extract_channel_name
from ebilbot.registry import Feature, registry
from ebilbot.services import Services
from ebilbot.store import StateStore

logger = logging.getLogger(__name__)

_PANEL_SECONDS = 900
_TEXT_CHANNELS = (
    discord.ChannelType.text,
    discord.ChannelType.news,
    discord.ChannelType.public_thread,
)
_STYLES = {
    "primary": discord.ButtonStyle.primary,
    "danger": discord.ButtonStyle.danger,
    "secondary": discord.ButtonStyle.secondary,
}


@registry.feature
class SettingsPanelFeature(Feature):
    title = "🎛️ Панель настроек"
    order = 72

    @commands.command(
        name="панель",
        aliases=["panel", "настройки"],
        brief="кнопки настроек журнала, каналов, Twitch, системы, радио и зала славы (администраторы)",
    )
    @commands.guild_only()
    @commands.has_permissions(administrator=True)
    async def panel(self, ctx: commands.Context[Any], section: str = "audit") -> None:
        assert ctx.guild is not None
        snapshot = take_snapshot(
            self.services.store,
            ctx.guild.id,
            section,
            None,
            _names(ctx.guild, _snapshot_ids(self.services.store, ctx.guild.id)),
        )
        text = render_panel(snapshot)
        view = SettingsPanel(self.services, ctx.guild.id, snapshot, None)
        sent = await ctx.reply(
            "Панель в этом канале. Нажимать может только администратор.",
            embed=_embed(text.title, text.description),
            view=view,
        )
        view.remember_message(sent)


class SettingsPanel(discord.ui.View):
    def __init__(
        self,
        services: Services,
        guild_id: int,
        snapshot: Any,
        twitch_channel_id: int | None,
    ) -> None:
        super().__init__(timeout=_PANEL_SECONDS)
        self.services = services
        self.guild_id = guild_id
        self.section = snapshot.section
        self.twitch_channel_id = twitch_channel_id
        self.panel_message: Any = None
        for spec in controls_for(snapshot):
            self.add_item(_component(spec))

    def remember_message(self, message: object) -> None:
        self.panel_message = message

    async def on_timeout(self) -> None:
        message = self.panel_message
        delete = getattr(message, "delete", None)
        if not callable(delete):
            return
        try:
            await delete()
        except discord.HTTPException:
            logger.info("Could not delete expired settings panel guild=%s", self.guild_id)
        except Exception as exc:
            logger.error("Settings panel timeout failed: %s", type(exc).__name__)

    @guard_interaction
    async def handle(self, interaction: discord.Interaction[Any], custom_id: str, values: tuple[str, ...]) -> None:
        if not await _guard(interaction, self.guild_id):
            return
        if custom_id == CONTROL_SECTION:
            section = normalize_section(values[0] if values else "audit")
            await self.redraw(interaction, section=section, twitch_channel_id=self.twitch_channel_id, notice=None)
            return
        if custom_id == CONTROL_TWITCH_DESTINATION:
            channel_id = _parse_id(values)
            if channel_id is None:
                await interaction.response.send_message("Некорректный канал.", ephemeral=True)
                return
            await self.redraw(
                interaction,
                section=self.section,
                twitch_channel_id=channel_id,
                notice=f"Новые подписки будут писать в <#{channel_id}>.",
            )
            return
        if custom_id == CONTROL_TWITCH_ADD:
            await interaction.response.send_modal(TwitchAddModal(self))
            return
        if custom_id == CONTROL_TWITCH_MESSAGE:
            await self._open_message_modal(interaction, values)
            return
        if custom_id == CONTROL_STARBOARD_THRESHOLD:
            current = str(self.services.store.starboard_settings(self.guild_id).threshold)
            await interaction.response.send_modal(StarboardThresholdModal(self, current))
            return
        if custom_id == CONTROL_STARBOARD_EMOJI:
            current = self.services.store.starboard_settings(self.guild_id).emoji
            await interaction.response.send_modal(StarboardEmojiModal(self, current))
            return
        if custom_id == CONTROL_STARBOARD_CHANNEL:
            blocked = _starboard_channel_blocker(interaction.guild, self.services.store, self.guild_id, values)
            if blocked is not None:
                await interaction.response.send_message(blocked, ephemeral=True)
                return
        effect = apply_control(self.services.store, self.guild_id, custom_id, values)
        await self.redraw(
            interaction,
            section=self.section,
            twitch_channel_id=self.twitch_channel_id,
            notice=effect.notice,
        )

    @guard_interaction
    async def submit_starboard_threshold(self, interaction: discord.Interaction[Any], raw: str) -> None:
        if not await _guard(interaction, self.guild_id):
            return
        effect = apply_control(self.services.store, self.guild_id, CONTROL_STARBOARD_THRESHOLD, (raw,))
        await self.redraw(
            interaction,
            section=self.section,
            twitch_channel_id=self.twitch_channel_id,
            notice=effect.notice,
        )

    @guard_interaction
    async def submit_starboard_emoji(self, interaction: discord.Interaction[Any], raw: str) -> None:
        if not await _guard(interaction, self.guild_id):
            return
        effect = apply_control(self.services.store, self.guild_id, CONTROL_STARBOARD_EMOJI, (raw,))
        await self.redraw(
            interaction,
            section=self.section,
            twitch_channel_id=self.twitch_channel_id,
            notice=effect.notice,
        )

    @guard_interaction
    async def submit_twitch_add(self, interaction: discord.Interaction[Any], raw_name: str, message: str) -> None:
        if not await _guard(interaction, self.guild_id):
            return
        blocked = twitch_add_blockers(raw_name, self.twitch_channel_id)
        if blocked is not None or self.twitch_channel_id is None:
            await interaction.response.send_message(blocked or "Сначала выберите канал Discord.", ephemeral=True)
            return
        name = extract_channel_name(raw_name)
        exists = await self.services.twitch.user_exists(name)
        if exists is None:
            await interaction.response.send_message(
                "Не удалось проверить канал на Twitch. Проверьте ключи API.",
                ephemeral=True,
            )
            return
        if not exists:
            await interaction.response.send_message(f"Не удалось найти канал '{name}' на Twitch.", ephemeral=True)
            return
        streams = await self.services.twitch.streams(name)
        effect = apply_twitch_add(
            self.services.store,
            self.guild_id,
            name,
            self.twitch_channel_id,
            message,
            is_live=bool(streams),
        )
        await self.redraw(
            interaction,
            section=self.section,
            twitch_channel_id=self.twitch_channel_id,
            notice=effect.notice,
        )

    @guard_interaction
    async def submit_twitch_message(self, interaction: discord.Interaction[Any], raw_name: str, message: str) -> None:
        if not await _guard(interaction, self.guild_id):
            return
        effect = apply_twitch_message(self.services.store, self.guild_id, raw_name, message)
        await self.redraw(
            interaction,
            section=self.section,
            twitch_channel_id=self.twitch_channel_id,
            notice=effect.notice,
        )

    async def redraw(
        self,
        interaction: discord.Interaction[Any],
        *,
        section: str,
        twitch_channel_id: int | None,
        notice: str | None,
    ) -> None:
        store = self.services.store
        ids = _snapshot_ids(store, self.guild_id)
        if twitch_channel_id is not None:
            ids.append(twitch_channel_id)
        snapshot = take_snapshot(
            store,
            self.guild_id,
            section,
            twitch_channel_id,
            _names(interaction.guild, ids),
        )
        text = render_panel(snapshot, notice=notice)
        view = SettingsPanel(self.services, self.guild_id, snapshot, twitch_channel_id)
        view.remember_message(interaction.message or self.panel_message)
        try:
            await interaction.response.edit_message(embed=_embed(text.title, text.description), view=view)
        except discord.HTTPException:
            logger.warning("Settings panel update failed guild=%s", self.guild_id, exc_info=True)

    async def _open_message_modal(self, interaction: discord.Interaction[Any], values: tuple[str, ...]) -> None:
        name = extract_channel_name(values[0] if values else "")
        current = ""
        found = False
        for subscription in self.services.store.twitch_subscriptions(self.guild_id):
            if subscription.channel_name == name:
                current = subscription.message
                found = True
                break
        if not name or not found:
            await interaction.response.send_message("Подписка не найдена.", ephemeral=True)
            return
        await interaction.response.send_modal(TwitchMessageModal(self, name, current))


class PanelButton(discord.ui.Button["SettingsPanel"]):
    def __init__(self, spec: ControlSpec) -> None:
        super().__init__(
            label=spec.label,
            custom_id=spec.custom_id,
            style=_STYLES.get(spec.style, discord.ButtonStyle.secondary),
            row=spec.row,
        )

    async def callback(self, interaction: discord.Interaction[Any]) -> None:
        view = self.view
        custom_id = self.custom_id
        if isinstance(view, SettingsPanel) and custom_id is not None:
            await view.handle(interaction, custom_id, ())


class PanelStringSelect(discord.ui.Select["SettingsPanel"]):
    def __init__(self, spec: ControlSpec) -> None:
        super().__init__(
            custom_id=spec.custom_id,
            placeholder=spec.label,
            min_values=spec.min_values,
            max_values=spec.max_values,
            options=[
                discord.SelectOption(
                    label=option.label,
                    value=option.value,
                    description=option.description or None,
                    default=option.default,
                )
                for option in spec.options
            ],
            row=spec.row,
        )

    async def callback(self, interaction: discord.Interaction[Any]) -> None:
        view = self.view
        if isinstance(view, SettingsPanel):
            await view.handle(interaction, self.custom_id, tuple(self.values))


class PanelUserSelect(discord.ui.UserSelect["SettingsPanel"]):
    def __init__(self, spec: ControlSpec) -> None:
        super().__init__(
            custom_id=spec.custom_id,
            placeholder=spec.label,
            min_values=1,
            max_values=1,
            row=spec.row,
        )

    async def callback(self, interaction: discord.Interaction[Any]) -> None:
        view = self.view
        if isinstance(view, SettingsPanel):
            await view.handle(interaction, self.custom_id, tuple(str(user.id) for user in self.values))


class PanelChannelSelect(discord.ui.ChannelSelect["SettingsPanel"]):
    def __init__(self, spec: ControlSpec) -> None:
        super().__init__(
            custom_id=spec.custom_id,
            placeholder=spec.label,
            channel_types=list(_TEXT_CHANNELS),
            min_values=1,
            max_values=1,
            row=spec.row,
        )

    async def callback(self, interaction: discord.Interaction[Any]) -> None:
        view = self.view
        if isinstance(view, SettingsPanel):
            await view.handle(interaction, self.custom_id, tuple(str(channel.id) for channel in self.values))


class StarboardThresholdModal(discord.ui.Modal):
    def __init__(self, panel: SettingsPanel, current: str) -> None:
        super().__init__(title="Порог зала славы")
        self.panel = panel
        self.value_input: discord.ui.TextInput[Any] = discord.ui.TextInput(
            label="Число реакций",
            default=current,
            max_length=4,
        )
        self.add_item(self.value_input)

    async def on_submit(self, interaction: discord.Interaction[Any]) -> None:
        await self.panel.submit_starboard_threshold(interaction, str(self.value_input.value))


class StarboardEmojiModal(discord.ui.Modal):
    def __init__(self, panel: SettingsPanel, current: str) -> None:
        super().__init__(title="Реакция зала славы")
        self.panel = panel
        self.value_input: discord.ui.TextInput[Any] = discord.ui.TextInput(
            label="Эмодзи",
            default=current[:64],
            max_length=64,
        )
        self.add_item(self.value_input)

    async def on_submit(self, interaction: discord.Interaction[Any]) -> None:
        await self.panel.submit_starboard_emoji(interaction, str(self.value_input.value))


class TwitchAddModal(discord.ui.Modal):
    def __init__(self, panel: SettingsPanel) -> None:
        super().__init__(title="Подписка Twitch")
        self.panel = panel
        self.name_input: discord.ui.TextInput[Any] = discord.ui.TextInput(
            label="Канал Twitch",
            placeholder="имя или ссылка",
            max_length=100,
        )
        self.message_input: discord.ui.TextInput[Any] = discord.ui.TextInput(
            label="Сообщение",
            placeholder="пусто — текст по умолчанию",
            required=False,
            max_length=1000,
            style=discord.TextStyle.paragraph,
        )
        self.add_item(self.name_input)
        self.add_item(self.message_input)

    async def on_submit(self, interaction: discord.Interaction[Any]) -> None:
        await self.panel.submit_twitch_add(interaction, str(self.name_input.value), str(self.message_input.value))


class TwitchMessageModal(discord.ui.Modal):
    def __init__(self, panel: SettingsPanel, channel_name: str, current: str) -> None:
        super().__init__(title="Сообщение Twitch")
        self.panel = panel
        self.channel_name = channel_name
        self.text_input: discord.ui.TextInput[Any] = discord.ui.TextInput(
            label="Сообщение",
            default=current[:1000],
            max_length=1000,
            style=discord.TextStyle.paragraph,
        )
        self.add_item(self.text_input)

    async def on_submit(self, interaction: discord.Interaction[Any]) -> None:
        await self.panel.submit_twitch_message(interaction, self.channel_name, str(self.text_input.value))


def _component(spec: ControlSpec) -> discord.ui.Item[Any]:
    if spec.kind == "button":
        return PanelButton(spec)
    if spec.kind == "channel":
        return PanelChannelSelect(spec)
    if spec.kind == "user":
        return PanelUserSelect(spec)
    return PanelStringSelect(spec)


def _embed(title: str, description: str) -> discord.Embed:
    embed = discord.Embed(title=title, description=description, color=0x5865F2)
    embed.set_footer(text=PANEL_FOOTER)
    return embed


async def _guard(interaction: discord.Interaction[Any], panel_guild_id: int) -> bool:
    permissions = getattr(interaction.user, "guild_permissions", None)
    is_admin = bool(permissions and permissions.administrator)
    if panel_interaction_allowed(
        is_administrator=is_admin,
        guild_id=interaction.guild_id,
        panel_guild_id=panel_guild_id,
    ):
        return True
    if not interaction.response.is_done():
        await interaction.response.send_message("Только администратор может менять эти настройки.", ephemeral=True)
    return False


def _starboard_channel_blocker(
    guild: object | None,
    store: StateStore,
    guild_id: int,
    values: tuple[str, ...],
) -> str | None:
    channel_id = _parse_id(values)
    if channel_id is None:
        return "Некорректный канал зала славы."
    getter = getattr(guild, "get_channel", None)
    channel = getter(channel_id) if callable(getter) else None
    if not isinstance(channel, discord.TextChannel):
        return "Укажите текстовый канал этого сервера."
    if not store.allows(guild_id, channel.id):
        return "Сначала разрешите боту этот канал командой `!канал добавить` в нём."
    me = getattr(guild, "me", None)
    if me is None:
        return "Боту нужны права видеть канал, отправлять сообщения и встраивать ссылки."
    permissions = channel.permissions_for(me)
    if not (permissions.view_channel and permissions.send_messages and permissions.embed_links):
        return "Боту нужны права видеть канал, отправлять сообщения и встраивать ссылки."
    return None


def _parse_id(values: tuple[str, ...]) -> int | None:
    if not values or not values[0].isdigit() or int(values[0]) <= 0:
        return None
    return int(values[0])


def _snapshot_ids(store: StateStore, guild_id: int) -> list[int]:
    audit = store.audit_settings(guild_id)
    ids = list(store.allowed_channels(guild_id))
    if audit.channel_id is not None:
        ids.append(audit.channel_id)
    system = store.system_channel(guild_id)
    if system is not None:
        ids.append(system)
    radio = store.radio_channel(guild_id)
    if radio is not None:
        ids.append(radio)
    starboard = store.starboard_settings(guild_id).channel_id
    if starboard is not None:
        ids.append(starboard)
    for subscription in store.twitch_subscriptions(guild_id):
        ids.append(subscription.discord_channel_id)
    return ids


def _names(guild: object | None, channel_ids: Iterable[int]) -> dict[int, str]:
    getter = getattr(guild, "get_channel", None)
    if not callable(getter):
        return {}
    found: dict[int, str] = {}
    for channel_id in channel_ids:
        channel = getter(channel_id)
        name = getattr(channel, "name", None)
        if isinstance(name, str) and name.strip():
            found[channel_id] = name.strip()
    return found
