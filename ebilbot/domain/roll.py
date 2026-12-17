"""Random-number command rules."""

from __future__ import annotations

import random

MAX_ROLL = 1_000_000


def roll(max_number: int | None, rng: random.Random | None = None) -> str:
    if max_number is None:
        return "❌ Укажите максимальное число! Пример: `!poll 100`"
    if max_number < 1:
        return "❌ Число должно быть больше 0!"
    if max_number > MAX_ROLL:
        return "❌ Число слишком большое! Максимум 1,000,000"
    generator = rng or random.SystemRandom()
    value = generator.randint(1, max_number)
    return f"🎲 Случайное число от 1 до {max_number}: **{value}**"
