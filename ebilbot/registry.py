"""Feature registry. Drop a module in ``ebilbot/features`` and it is loaded."""

from __future__ import annotations

from typing import Any, ClassVar

from discord.ext import commands

from ebilbot.command_guard import install_command_guards
from ebilbot.services import Services


class Feature(commands.Cog):
    """Base class for a slice of bot behavior.

    Subclasses stay small: command handlers, plus calls into ``domain`` and
    ``integrations``. Set ``title`` and ``order`` so ``!помощь`` can list them.
    Put a Russian ``brief`` on every command; ``help_lines`` uses it.
    """

    title: ClassVar[str] = "Прочее"
    order: ClassVar[int] = 100

    def __init__(self, bot: commands.Bot, services: Services) -> None:
        super().__init__()
        self.bot = bot
        self.services = services
        install_command_guards(self)

    def help_lines(self) -> list[str]:
        lines: list[str] = []
        for command in self.get_commands():
            lines.append(format_command_usage(command))
            if isinstance(command, commands.Group):
                for subcommand in _unique_commands(command.all_commands):
                    lines.append(format_command_usage(subcommand))
        return lines


class FeatureRegistry:
    def __init__(self) -> None:
        self._classes: list[type[Feature]] = []

    def feature(self, cls: type[Feature]) -> type[Feature]:
        if cls not in self._classes:
            self._classes.append(cls)
        return cls

    @property
    def features(self) -> tuple[type[Feature], ...]:
        return tuple(self._classes)

    async def load(self, bot: commands.Bot, services: Services) -> None:
        ordered = sorted(self._classes, key=lambda item: (item.order, item.title, item.__name__))
        for cls in ordered:
            await bot.add_cog(cls(bot, services))


registry = FeatureRegistry()


def format_command_usage(command: commands.Command[Any, ..., Any]) -> str:
    parent = command.parent
    parent_name = parent.qualified_name if isinstance(parent, commands.Command) else None
    names = [command.qualified_name]
    for alias in command.aliases:
        names.append(alias if parent_name is None else f"{parent_name} {alias}")
    rendered = " / ".join(f"`!{name}`" for name in names)
    summary = command.brief or "без описания"
    return f"{rendered} — {summary}"


def _unique_commands(commands_map: dict[str, commands.Command[Any, ..., Any]]) -> list[commands.Command[Any, ..., Any]]:
    seen: set[int] = set()
    ordered: list[commands.Command[Any, ..., Any]] = []
    for command in commands_map.values():
        marker = id(command)
        if marker in seen:
            continue
        seen.add(marker)
        ordered.append(command)
    return ordered
