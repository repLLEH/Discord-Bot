"""Button-panel controls for settings that already live in the JSON state.

Identifiers stay English. Russian strings are labels and notices shown in Discord.
The functions here do not import discord.py, so tests can run them without a gateway.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass, replace

from ebilbot.domain.audit import EVENT_TYPES, KNOWN_EVENT_KEYS, clip, event_title, resolve_event_key
from ebilbot.domain.cleanup import cleanup_status
from ebilbot.domain.radio import ROTATION, SELECTABLE, STATION_INDEX, Station
from ebilbot.domain.starboard import MAX_THRESHOLD, StarboardSettings, valid_emoji
from ebilbot.domain.twitch import default_twitch_message, extract_channel_name
from ebilbot.store import StateStore

SECTION_AUDIT = "audit"
SECTION_CHANNELS = "channels"
SECTION_TWITCH = "twitch"
SECTION_BOT = "bot"
SECTION_RADIO = "radio"
SECTION_STARBOARD = "starboard"
SECTIONS: frozenset[str] = frozenset(
    {SECTION_AUDIT, SECTION_CHANNELS, SECTION_TWITCH, SECTION_BOT, SECTION_RADIO, SECTION_STARBOARD}
)

CONTROL_SECTION = "ebil:panel:section"
CONTROL_AUDIT_CHANNEL = "ebil:audit:channel"
CONTROL_AUDIT_RESET = "ebil:audit:reset"
CONTROL_AUDIT_ALL_ON = "ebil:audit:all_on"
CONTROL_AUDIT_ALL_OFF = "ebil:audit:all_off"
CONTROL_AUDIT_TYPES = "ebil:audit:types"
CONTROL_AUDIT_IGNORE = "ebil:audit:ignore"
CONTROL_CHANNELS_ADD = "ebil:channels:add"
CONTROL_CHANNELS_REMOVE = "ebil:channels:remove"
CONTROL_CHANNELS_RESET = "ebil:channels:reset"
CONTROL_TWITCH_DESTINATION = "ebil:twitch:destination"
CONTROL_TWITCH_ADD = "ebil:twitch:add"
CONTROL_TWITCH_REMOVE = "ebil:twitch:remove"
CONTROL_TWITCH_MESSAGE = "ebil:twitch:message"
CONTROL_SYSTEM_CHANNEL = "ebil:bot:system"
CONTROL_SYSTEM_RESET = "ebil:bot:system_reset"
CONTROL_RADIO_CHANNEL = "ebil:bot:radio"
CONTROL_RADIO_RESET = "ebil:bot:radio_reset"
CONTROL_RADIO_PRIMARY = "ebil:radio:primary"
CONTROL_RADIO_BACKUPS = "ebil:radio:backups"
CONTROL_RADIO_DEFAULTS = "ebil:radio:defaults"
CONTROL_CLEANUP_ON = "ebil:bot:cleanup_on"
CONTROL_CLEANUP_OFF = "ebil:bot:cleanup_off"
CONTROL_STARBOARD_CHANNEL = "ebil:starboard:channel"
CONTROL_STARBOARD_OFF = "ebil:starboard:off"
CONTROL_STARBOARD_ANY_ON = "ebil:starboard:any_on"
CONTROL_STARBOARD_ANY_OFF = "ebil:starboard:any_off"
CONTROL_STARBOARD_THRESHOLD = "ebil:starboard:threshold"
CONTROL_STARBOARD_EMOJI = "ebil:starboard:emoji"

PANEL_FOOTER = "Кнопки доступны администратору. Команды с ! продолжают работать. Панель слушает 15 минут, затем сообщение удаляется."


@dataclass(frozen=True)
class PanelEffect:
    ok: bool
    notice: str


@dataclass(frozen=True)
class NamedChannel:
    channel_id: int
    name: str


@dataclass(frozen=True)
class TwitchRow:
    name: str
    discord_channel_id: int
    message: str
    is_live: bool


@dataclass(frozen=True)
class PanelSnapshot:
    section: str
    audit_channel_id: int | None
    audit_enabled: frozenset[str]
    audit_ignored: tuple[int, ...]
    allowed_channels: tuple[NamedChannel, ...]
    twitch: tuple[TwitchRow, ...]
    twitch_destination_id: int | None
    system_channel_id: int | None
    radio_channel_id: int | None
    radio_rotation: tuple[Station, ...]
    cleanup_enabled: bool
    cleanup_seconds: int
    starboard: StarboardSettings


@dataclass(frozen=True)
class OptionSpec:
    value: str
    label: str
    default: bool = False
    description: str = ""


@dataclass(frozen=True)
class ControlSpec:
    kind: str
    custom_id: str
    label: str
    row: int
    style: str = "secondary"
    options: tuple[OptionSpec, ...] = ()
    min_values: int = 1
    max_values: int = 1


@dataclass(frozen=True)
class PanelText:
    title: str
    description: str
    footer: str = PANEL_FOOTER


def panel_allowed(is_administrator: bool) -> bool:
    """Same gate as the admin prefix commands: administrator only."""
    return is_administrator


def panel_interaction_allowed(*, is_administrator: bool, guild_id: int | None, panel_guild_id: int) -> bool:
    return guild_id == panel_guild_id and panel_allowed(is_administrator)


def normalize_section(raw: str) -> str:
    text = raw.strip().casefold()
    if text in {SECTION_CHANNELS, "каналы", "канал"}:
        return SECTION_CHANNELS
    if text in {SECTION_TWITCH, "твич"}:
        return SECTION_TWITCH
    if text in {SECTION_AUDIT, "журнал", "лог"}:
        return SECTION_AUDIT
    if text in {SECTION_BOT, "бот", "система"}:
        return SECTION_BOT
    if text in {SECTION_RADIO, "радио"}:
        return SECTION_RADIO
    if text in {SECTION_STARBOARD, "зал", "слава", "star"}:
        return SECTION_STARBOARD
    return SECTION_AUDIT


def take_snapshot(
    store: StateStore,
    guild_id: int,
    section: str,
    twitch_destination_id: int | None,
    channel_names: Mapping[int, str] | None = None,
) -> PanelSnapshot:
    names = channel_names or {}
    audit = store.audit_settings(guild_id)
    allowed = tuple(
        NamedChannel(channel_id, _channel_label(channel_id, names))
        for channel_id in store.allowed_channels(guild_id)
    )
    twitch = tuple(
        TwitchRow(
            name=item.channel_name,
            discord_channel_id=item.discord_channel_id,
            message=item.message,
            is_live=item.is_live,
        )
        for item in store.twitch_subscriptions(guild_id)
    )
    destination = twitch_destination_id if twitch_destination_id is not None and twitch_destination_id > 0 else None
    cleanup = store.cleanup_settings(guild_id)
    return PanelSnapshot(
        section=normalize_section(section),
        audit_channel_id=audit.channel_id,
        audit_enabled=audit.enabled,
        audit_ignored=tuple(sorted(audit.ignored_users)),
        allowed_channels=allowed,
        twitch=twitch,
        twitch_destination_id=destination,
        system_channel_id=store.system_channel(guild_id),
        radio_channel_id=store.radio_channel(guild_id),
        radio_rotation=store.radio_rotation(guild_id),
        cleanup_enabled=cleanup.enabled,
        cleanup_seconds=cleanup.seconds,
        starboard=store.starboard_settings(guild_id),
    )


def controls_for(snapshot: PanelSnapshot) -> tuple[ControlSpec, ...]:
    section = snapshot.section
    items = [_section_spec(section)]
    if section == SECTION_CHANNELS:
        items.extend(_channel_controls(snapshot))
    elif section == SECTION_TWITCH:
        items.extend(_twitch_controls(snapshot))
    elif section == SECTION_BOT:
        items.extend(_bot_controls())
    elif section == SECTION_RADIO:
        items.extend(_radio_controls(snapshot))
    elif section == SECTION_STARBOARD:
        items.extend(_starboard_controls())
    else:
        items.extend(_audit_controls(snapshot))
    return tuple(items)


def render_panel(snapshot: PanelSnapshot, *, notice: str | None = None) -> PanelText:
    lines: list[str] = []
    if notice:
        lines.append(notice)
        lines.append("")
    if snapshot.section == SECTION_CHANNELS:
        title = "⚙️ Каналы бота"
        lines.extend(_channel_lines(snapshot))
    elif snapshot.section == SECTION_TWITCH:
        title = "🔴 Twitch"
        lines.extend(_twitch_lines(snapshot))
    elif snapshot.section == SECTION_BOT:
        title = "🤖 Бот"
        lines.extend(_bot_lines(snapshot))
    elif snapshot.section == SECTION_STARBOARD:
        title = "⭐ Зал славы"
        lines.extend(_starboard_lines(snapshot))
    elif snapshot.section == SECTION_RADIO:
        title = "📻 Настройки радио"
        primary, *backups = snapshot.radio_rotation
        channel = snapshot.radio_channel_id
        lines.extend([
            f"Основная станция: **{primary.name}**",
            "Резервные станции: " + (" → ".join(item.name for item in backups) or "нет"),
            "Канал голосовых команд: " + (f"<#{channel}>" if channel else "везде, где бот отвечает"),
            "",
            "При запуске `!радио` бот пробует основную станцию, затем резервные по порядку каталога.",
            "Снимите все отметки во втором меню станций, чтобы отключить резерв.",
            "Разовый выбор: `!радио sakura`. Список: `!радио_выбор`.",
        ])
    else:
        title = "📜 Журнал сервера"
        lines.extend(_audit_lines(snapshot))
    description = "\n".join(lines).strip()
    if len(description) > 4000:
        description = description[:3999] + "…"
    return PanelText(title, description)


def apply_control(
    store: StateStore,
    guild_id: int,
    custom_id: str,
    values: Collection[str] = (),
) -> PanelEffect:
    """Apply one panel control. Unknown ids and bad values leave the store unchanged."""
    if custom_id == CONTROL_AUDIT_CHANNEL:
        channel_id = _first_id(values)
        if channel_id is None:
            return PanelEffect(False, "Некорректный канал журнала.")
        store.set_audit_channel(guild_id, channel_id)
        return PanelEffect(True, f"Канал журнала: <#{channel_id}>.")
    if custom_id == CONTROL_AUDIT_RESET:
        store.set_audit_channel(guild_id, None)
        return PanelEffect(True, "Канал журнала сброшен. Включённые типы сохранены.")
    if custom_id == CONTROL_AUDIT_ALL_ON:
        store.set_audit_events(guild_id, KNOWN_EVENT_KEYS)
        return PanelEffect(True, "Включены все типы событий.")
    if custom_id == CONTROL_AUDIT_ALL_OFF:
        store.set_audit_events(guild_id, ())
        return PanelEffect(True, "Все типы событий выключены.")
    if custom_id == CONTROL_AUDIT_TYPES:
        keys = audit_keys_from_selection(values)
        store.set_audit_events(guild_id, keys)
        return PanelEffect(True, f"Включено типов: {len(keys)}.")
    if custom_id == CONTROL_AUDIT_IGNORE:
        user_id = _first_id(values)
        if user_id is None:
            return PanelEffect(False, "Некорректный пользователь.")
        if store.set_audit_ignored(guild_id, user_id, True):
            return PanelEffect(True, f"<@{user_id}> добавлен в исключения журнала.")
        return PanelEffect(False, f"<@{user_id}> уже в исключениях журнала.")
    if custom_id == CONTROL_CHANNELS_ADD:
        channel_id = _first_id(values)
        if channel_id is None:
            return PanelEffect(False, "Некорректный канал.")
        if store.add_channel(guild_id, channel_id):
            return PanelEffect(True, f"Канал <#{channel_id}> добавлен в список разрешённых.")
        return PanelEffect(False, f"Канал <#{channel_id}> уже в списке.")
    if custom_id == CONTROL_CHANNELS_REMOVE:
        channel_id = _first_id(values)
        if channel_id is None:
            return PanelEffect(False, "Некорректный канал.")
        if store.remove_channel(guild_id, channel_id):
            return PanelEffect(True, f"Канал <#{channel_id}> убран из списка.")
        return PanelEffect(False, f"Канал <#{channel_id}> не найден в списке.")
    if custom_id == CONTROL_CHANNELS_RESET:
        store.reset_channels(guild_id)
        return PanelEffect(True, "Список каналов сброшен. Бот снова отвечает везде.")
    if custom_id == CONTROL_SYSTEM_CHANNEL:
        channel_id = _first_id(values)
        if channel_id is None:
            return PanelEffect(False, "Некорректный канал системных сообщений.")
        store.set_system_channel(guild_id, channel_id)
        return PanelEffect(True, f"Системные сообщения: <#{channel_id}>.")
    if custom_id == CONTROL_SYSTEM_RESET:
        store.set_system_channel(guild_id, None)
        return PanelEffect(True, "Канал системных сообщений сброшен.")
    if custom_id == CONTROL_RADIO_CHANNEL:
        channel_id = _first_id(values)
        if channel_id is None:
            return PanelEffect(False, "Некорректный канал радио.")
        store.set_radio_channel(guild_id, channel_id)
        return PanelEffect(True, f"Команды радио: <#{channel_id}>.")
    if custom_id == CONTROL_RADIO_RESET:
        store.set_radio_channel(guild_id, None)
        return PanelEffect(True, "Канал радио сброшен.")
    if custom_id == CONTROL_RADIO_PRIMARY:
        primary = STATION_INDEX.get(next(iter(values), ""))
        if primary is None or len(values) != 1:
            return PanelEffect(False, "Выберите одну станцию из каталога.")
        backups = store.radio_rotation(guild_id)[1:]
        store.set_radio_rotation(guild_id, (primary, *(item for item in backups if item != primary)))
        return PanelEffect(True, f"При следующем запуске первой будет {primary.name}.")
    if custom_id == CONTROL_RADIO_BACKUPS:
        primary = store.radio_rotation(guild_id)[0]
        if any(key not in STATION_INDEX or key == primary.key for key in values):
            return PanelEffect(False, "Выберите резервные станции из каталога, кроме основной.")
        selected = tuple(item for item in SELECTABLE if item.key in values)
        store.set_radio_rotation(guild_id, (primary, *selected))
        return PanelEffect(True, "Резервные станции сохранены." if selected else "Резерв отключён.")
    if custom_id == CONTROL_RADIO_DEFAULTS:
        store.set_radio_rotation(guild_id, ROTATION)
        return PanelEffect(True, "Восстановлен стандартный порядок станций.")
    if custom_id == CONTROL_CLEANUP_ON:
        store.set_cleanup(guild_id, enabled=True)
        seconds = store.cleanup_settings(guild_id).seconds
        return PanelEffect(True, cleanup_status(True, seconds))
    if custom_id == CONTROL_CLEANUP_OFF:
        store.set_cleanup(guild_id, enabled=False)
        return PanelEffect(True, "Очистка выключена.")
    if custom_id == CONTROL_STARBOARD_CHANNEL:
        channel_id = _first_id(values)
        if channel_id is None:
            return PanelEffect(False, "Некорректный канал зала славы.")
        if not store.allows(guild_id, channel_id):
            return PanelEffect(False, "Сначала разрешите боту этот канал командой `!канал добавить` в нём.")
        settings = replace(store.starboard_settings(guild_id), channel_id=channel_id)
        store.set_starboard_settings(guild_id, settings)
        return PanelEffect(True, f"Зал славы: <#{channel_id}>.")
    if custom_id == CONTROL_STARBOARD_OFF:
        settings = replace(store.starboard_settings(guild_id), channel_id=None)
        store.set_starboard_settings(guild_id, settings)
        return PanelEffect(True, "Зал славы выключен.")
    if custom_id == CONTROL_STARBOARD_ANY_ON:
        settings = replace(store.starboard_settings(guild_id), any_reactions=True)
        store.set_starboard_settings(guild_id, settings)
        return PanelEffect(True, "Зал славы считает любые реакции.")
    if custom_id == CONTROL_STARBOARD_ANY_OFF:
        settings = replace(store.starboard_settings(guild_id), any_reactions=False)
        store.set_starboard_settings(guild_id, settings)
        emoji = store.starboard_settings(guild_id).emoji
        return PanelEffect(True, f"Зал славы снова считает только {emoji}.")
    if custom_id == CONTROL_STARBOARD_THRESHOLD:
        raw = next(iter(values), "").strip()
        if not raw.isdecimal() or not 1 <= int(raw) <= MAX_THRESHOLD:
            return PanelEffect(False, f"Укажите целое число реакций от 1 до {MAX_THRESHOLD}.")
        settings = replace(store.starboard_settings(guild_id), threshold=int(raw))
        store.set_starboard_settings(guild_id, settings)
        return PanelEffect(True, f"Порог зала славы: {settings.threshold}.")
    if custom_id == CONTROL_STARBOARD_EMOJI:
        emoji = next(iter(values), "").strip()
        if not valid_emoji(emoji):
            return PanelEffect(False, "Укажите один эмодзи, например 🔥, или эмодзи сервера.")
        settings = replace(store.starboard_settings(guild_id), emoji=emoji)
        store.set_starboard_settings(guild_id, settings)
        return PanelEffect(True, f"Реакция зала славы: {emoji}.")
    if custom_id == CONTROL_TWITCH_REMOVE:
        name = extract_channel_name(next(iter(values), ""))
        if not name:
            return PanelEffect(False, "Не удалось определить имя канала.")
        if store.remove_twitch(guild_id, name):
            return PanelEffect(True, f"Канал '{name}' удалён из мониторинга.")
        return PanelEffect(False, f"Канал '{name}' не найден в списке мониторинга.")
    return PanelEffect(False, "Неизвестная кнопка.")


def audit_keys_from_selection(selected: Collection[str]) -> list[str]:
    """Canonical event keys from a multi-select. Aliases count, unknown values do not."""
    found: set[str] = set()
    for item in selected:
        key = resolve_event_key(str(item))
        if key is not None:
            found.add(key)
    return sorted(found)


def twitch_add_blockers(raw_name: str, discord_channel_id: int | None) -> str | None:
    """Local reasons to refuse a new Twitch watch before any HTTP call."""
    if not extract_channel_name(raw_name):
        return "Не удалось определить имя канала."
    if discord_channel_id is None or discord_channel_id <= 0:
        return "Сначала выберите канал Discord, куда писать уведомление."
    return None


def apply_twitch_add(
    store: StateStore,
    guild_id: int,
    raw_name: str,
    discord_channel_id: int,
    message: str,
    *,
    is_live: bool,
) -> PanelEffect:
    blocked = twitch_add_blockers(raw_name, discord_channel_id)
    if blocked is not None:
        return PanelEffect(False, blocked)
    name = extract_channel_name(raw_name)
    text = message.strip() or default_twitch_message(name)
    store.add_twitch(
        guild_id,
        name,
        discord_channel_id=discord_channel_id,
        message=text,
        is_live=is_live,
    )
    return PanelEffect(True, f"Канал '{name}' добавлен. Уведомления пойдут в <#{discord_channel_id}>.")


def apply_twitch_message(store: StateStore, guild_id: int, raw_name: str, message: str) -> PanelEffect:
    name = extract_channel_name(raw_name)
    text = message.strip()
    if not name:
        return PanelEffect(False, "Не удалось определить имя канала.")
    if not text:
        return PanelEffect(False, "Сообщение не может быть пустым.")
    if store.set_twitch_message(guild_id, name, text):
        return PanelEffect(True, f"Сообщение для канала '{name}' обновлено.")
    return PanelEffect(
        False,
        f"Канал '{name}' не найден в списке мониторинга. Сначала добавьте его.",
    )


def _section_spec(section: str) -> ControlSpec:
    options = (
        OptionSpec(SECTION_AUDIT, "Журнал", default=section == SECTION_AUDIT, description="Канал и типы событий"),
        OptionSpec(SECTION_CHANNELS, "Каналы", default=section == SECTION_CHANNELS, description="Где бот отвечает"),
        OptionSpec(SECTION_TWITCH, "Twitch", default=section == SECTION_TWITCH, description="Уведомления о стримах"),
        OptionSpec(SECTION_BOT, "Бот", default=section == SECTION_BOT, description="Система, радио, очистка"),
        OptionSpec(SECTION_RADIO, "Радио", default=section == SECTION_RADIO, description="Станции и канал команд"),
        OptionSpec(SECTION_STARBOARD, "Зал славы", default=section == SECTION_STARBOARD, description="Канал, порог и реакции"),
    )
    return ControlSpec("select", CONTROL_SECTION, "Раздел", 0, options=options, min_values=1, max_values=1)


def _bot_controls() -> list[ControlSpec]:
    return [
        ControlSpec("channel", CONTROL_SYSTEM_CHANNEL, "Канал системных сообщений", 1),
        ControlSpec("button", CONTROL_SYSTEM_RESET, "Сбросить систему", 2, style="danger"),
        ControlSpec("channel", CONTROL_RADIO_CHANNEL, "Канал радио", 3),
        ControlSpec("button", CONTROL_RADIO_RESET, "Сбросить канал радио", 2, style="secondary"),
        ControlSpec("button", CONTROL_CLEANUP_ON, "Очистка вкл", 4, style="primary"),
        ControlSpec("button", CONTROL_CLEANUP_OFF, "Очистка выкл", 4, style="danger"),
    ]


def _radio_controls(snapshot: PanelSnapshot) -> list[ControlSpec]:
    primary, *backups = snapshot.radio_rotation
    stations = tuple(
        OptionSpec(item.key, item.name, default=item == primary, description=item.description)
        for item in SELECTABLE
    )
    reserves = tuple(
        OptionSpec(item.key, item.name, default=item in backups, description=item.description)
        for item in SELECTABLE if item != primary
    )
    return [
        ControlSpec("select", CONTROL_RADIO_PRIMARY, "Основная станция", 1, options=stations),
        ControlSpec(
            "select", CONTROL_RADIO_BACKUPS, "Резервные станции", 2,
            options=reserves, min_values=0, max_values=len(reserves),
        ),
        ControlSpec("channel", CONTROL_RADIO_CHANNEL, "Канал голосовых команд", 3),
        ControlSpec("button", CONTROL_RADIO_DEFAULTS, "Сбросить станции", 4),
        ControlSpec("button", CONTROL_RADIO_RESET, "Сбросить канал радио", 4),
    ]


def _starboard_controls() -> list[ControlSpec]:
    return [
        ControlSpec("channel", CONTROL_STARBOARD_CHANNEL, "Канал зала славы", 1),
        ControlSpec("button", CONTROL_STARBOARD_OFF, "Выключить зал", 2, style="danger"),
        ControlSpec("button", CONTROL_STARBOARD_ANY_ON, "Любые вкл", 2, style="primary"),
        ControlSpec("button", CONTROL_STARBOARD_ANY_OFF, "Любые выкл", 2, style="secondary"),
        ControlSpec("button", CONTROL_STARBOARD_THRESHOLD, "Задать порог", 3),
        ControlSpec("button", CONTROL_STARBOARD_EMOJI, "Задать реакцию", 4),
    ]


def _audit_controls(snapshot: PanelSnapshot) -> list[ControlSpec]:
    type_options = tuple(
        OptionSpec(
            item.key,
            _fit(item.title, 100),
            default=item.key in snapshot.audit_enabled,
            description=item.key,
        )
        for item in EVENT_TYPES[:25]
    )
    return [
        ControlSpec("channel", CONTROL_AUDIT_CHANNEL, "Канал журнала", 1),
        ControlSpec("button", CONTROL_AUDIT_RESET, "Сбросить канал", 2, style="danger"),
        ControlSpec("button", CONTROL_AUDIT_ALL_ON, "Включить все", 2, style="primary"),
        ControlSpec("button", CONTROL_AUDIT_ALL_OFF, "Выключить все", 2, style="secondary"),
        ControlSpec(
            "select",
            CONTROL_AUDIT_TYPES,
            "Типы событий",
            3,
            options=type_options,
            min_values=0,
            max_values=max(1, len(type_options)),
        ),
        ControlSpec("user", CONTROL_AUDIT_IGNORE, "Добавить в исключения", 4),
    ]


def _channel_controls(snapshot: PanelSnapshot) -> list[ControlSpec]:
    items = [
        ControlSpec("channel", CONTROL_CHANNELS_ADD, "Добавить канал", 1),
        ControlSpec("button", CONTROL_CHANNELS_RESET, "Сбросить список", 2, style="danger"),
    ]
    if snapshot.allowed_channels:
        options = tuple(
            OptionSpec(str(item.channel_id), _fit(item.name, 100), description=str(item.channel_id))
            for item in snapshot.allowed_channels[:25]
        )
        items.append(
            ControlSpec(
                "select",
                CONTROL_CHANNELS_REMOVE,
                "Убрать канал",
                3,
                options=options,
                max_values=1,
            )
        )
    return items


def _twitch_controls(snapshot: PanelSnapshot) -> list[ControlSpec]:
    items = [
        ControlSpec("channel", CONTROL_TWITCH_DESTINATION, "Канал для уведомлений", 1),
        ControlSpec("button", CONTROL_TWITCH_ADD, "Добавить подписку", 2, style="primary"),
    ]
    if not snapshot.twitch:
        return items
    remove_options = tuple(OptionSpec(item.name, _fit(item.name, 100)) for item in snapshot.twitch[:25])
    message_options = tuple(
        OptionSpec(item.name, _fit(item.name, 100), description=_fit(item.message, 100)) for item in snapshot.twitch[:25]
    )
    items.append(ControlSpec("select", CONTROL_TWITCH_REMOVE, "Удалить подписку", 3, options=remove_options))
    items.append(ControlSpec("select", CONTROL_TWITCH_MESSAGE, "Изменить сообщение", 4, options=message_options))
    return items


def _audit_lines(snapshot: PanelSnapshot) -> list[str]:
    if snapshot.audit_channel_id is None:
        channel = "Канал: не задан. Пока канал не задан, события не отправляются."
    else:
        channel = f"Канал: <#{snapshot.audit_channel_id}>"
    lines = [
        channel,
        f"Включено типов: {len(snapshot.audit_enabled)} из {len(EVENT_TYPES)}.",
        "В меню «Типы событий» отмеченные пункты включены.",
        _ignored_line(snapshot.audit_ignored),
        "Убрать исключение: `!лог вернуть` и упоминание или id.",
        "",
    ]
    for item in EVENT_TYPES:
        mark = "вкл" if item.key in snapshot.audit_enabled else "выкл"
        lines.append(f"`{item.key}` — {event_title(item.key)}: {mark}")
    return lines


def _ignored_line(user_ids: tuple[int, ...]) -> str:
    if not user_ids:
        return "Исключения: нет"
    shown = ", ".join(f"<@{user_id}>" for user_id in user_ids[:20])
    extra = "" if len(user_ids) <= 20 else f" и ещё {len(user_ids) - 20}"
    return f"Исключения: {shown}{extra}"


def _bot_lines(snapshot: PanelSnapshot) -> list[str]:
    system = "не задан" if snapshot.system_channel_id is None else f"<#{snapshot.system_channel_id}>"
    radio = "везде, где бот отвечает" if snapshot.radio_channel_id is None else f"<#{snapshot.radio_channel_id}>"
    return [
        f"Системные сообщения: {system}.",
        f"Команды радио: {radio}.",
        cleanup_status(snapshot.cleanup_enabled, snapshot.cleanup_seconds),
        "Журнал, зал славы, панели, видео и уведомления Twitch не удаляются.",
    ]


def _starboard_lines(snapshot: PanelSnapshot) -> list[str]:
    settings = snapshot.starboard
    channel = "выключен" if settings.channel_id is None else f"<#{settings.channel_id}>"
    reaction = "любые" if settings.any_reactions else settings.emoji
    return [
        f"Канал: {channel}.",
        f"Реакция: {reaction}.",
        f"Порог: {settings.threshold}.",
        "Любые реакции: " + ("вкл" if settings.any_reactions else "выкл") + ".",
        "Чтобы включить зал, выберите канал. Порог и реакцию задают кнопки с формой.",
        "При ограниченном списке каналов разрешите и зал, и источники.",
    ]


def _channel_lines(snapshot: PanelSnapshot) -> list[str]:
    if not snapshot.allowed_channels:
        return ["Список пуст: бот отвечает во всех каналах."]
    lines = ["Бот отвечает только в этих каналах:", ""]
    for item in snapshot.allowed_channels:
        lines.append(f"<#{item.channel_id}> — {item.name}")
    return lines


def _twitch_lines(snapshot: PanelSnapshot) -> list[str]:
    if snapshot.twitch_destination_id is None:
        lines = ["Для новой подписки сначала выберите канал Discord."]
    else:
        lines = [f"Новая подписка будет писать в <#{snapshot.twitch_destination_id}>."]
    lines.append("Сменить чат уже добавленной подписки: `!twitch канал <канал> #чат`.")
    if not snapshot.twitch:
        lines.append("Нет отслеживаемых каналов.")
        return lines
    lines.append("")
    for item in snapshot.twitch:
        status = "в эфире" if item.is_live else "не в эфире"
        lines.append(
            f"`{item.name}` — {status}, уведомление в <#{item.discord_channel_id}>\nСообщение: {clip(item.message, 120)}"
        )
    return lines


def _channel_label(channel_id: int, names: Mapping[int, str]) -> str:
    name = names.get(channel_id, "")
    if name.strip():
        return name.strip()
    return f"id {channel_id}"


def _first_id(values: Collection[str]) -> int | None:
    for item in values:
        text = str(item).strip()
        if text.isdigit() and int(text) > 0:
            return int(text)
    return None


def _fit(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[: limit - 1] + "…"
