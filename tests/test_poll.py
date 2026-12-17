import random
from typing import Any

from ebilbot.domain.roll import roll
from tests.fakes import FakeCtx


def test_roll_rejects_missing_zero_and_huge_values() -> None:
    assert "Укажите максимальное число" in roll(None)
    assert "больше 0" in roll(0)
    assert "1,000,000" in roll(1_000_001)


def test_roll_uses_injected_rng() -> None:
    assert roll(10, random.Random(1)) == roll(10, random.Random(1))
    assert "**1**" in roll(1)


async def test_poll_command_path(harness: Any) -> None:
    cog = harness.bot.get_cog("RandomFeature")
    assert cog is not None
    ctx = FakeCtx()
    await cog.poll(ctx, 1)
    assert ctx.messages[0]["content"] == "🎲 Случайное число от 1 до 1: **1**"

    ctx = FakeCtx()
    await cog.poll(ctx, None)
    assert "Укажите максимальное число" in ctx.messages[0]["content"]

    ctx = FakeCtx()
    await cog.poll(ctx, 0)
    assert "больше 0" in ctx.messages[0]["content"]
