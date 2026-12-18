# Как добавить команду

Ядро (`ebilbot/bot.py`, реестр, шлюз каналов) для новой команды менять не нужно. Точка расширения — каталог `ebilbot/features/`.

## Шаги

1. Создайте `ebilbot/features/<имя>.py`. Имя с `_` в начале пакет не загрузит: так помечают черновик.
2. Объявите подкласс `Feature`, задайте `title` (заголовок секции в `!помощь`) и `order` (меньше — выше).
3. Повесьте `@registry.feature` на класс.
4. Команды описывайте декораторами `discord.py`. В `brief` пишите короткую русскую фразу: из неё собирается справка.
5. Логику без Discord кладите в `ebilbot/domain/`, сетевые вызовы — в `ebilbot/integrations/`. В Cog остаётся разбор `ctx` и ответ.
6. Если нужны настройки, добавьте поле в `Settings`, чтение в `Settings.from_env`, строку в `.env.example` и абзац в `docs/configuration.md`.
7. Покройте чистое правило тестом. Для пути команды вызовите объект команды с поддельным контекстом, как в `tests/test_poll.py`.
8. Если команда входит в обязательный набор бота, допишите её `qualified_name` в `EXPECTED` в `tests/test_registry.py`. Этот тест ловит случайно пропавшую команду.
9. Запустите `pytest` и `mypy`.

Перезапуск процесса подхватывает новый модуль сам: `discover_features` импортирует все подходящие файлы. Править список импортов не надо.

## Минимальный модуль

Файл `ebilbot/features/ping.py`:

```python
from typing import Any

from discord.ext import commands

from ebilbot.registry import Feature, registry


@registry.feature
class PingFeature(Feature):
    title = "🏓 Проверка"
    order = 90

    @commands.command(name="пинг", brief="ответить понг")
    async def ping(self, ctx: commands.Context[Any]) -> None:
        await ctx.reply("понг")
```

После запуска появятся `!пинг` и строка в `!помощь`. Рабочий вариант этого примера, на отдельном `FeatureRegistry`, лежит в `tests/test_registry.py` (`test_new_feature_registers_without_editing_core`). В каталог `features/` его не кладут, иначе команда попадёт в прод.

## Что уже есть у Cog

- `self.bot` — экземпляр `EbilBot`.
- `self.services.settings` — настройки.
- `self.services.http` — общий HTTP-клиент. Новый внешний API лучше обернуть классом рядом с `integrations/`, а не вызывать `aiohttp` из Cog.
- `self.services.store` — состояние гильдии. Новые долгоживущие данные добавляйте методами хранилища, не вторым файлом сбоку.
- `self.services.cache` — общий TTL-кэш. `!кэш` и `!обновить` уже смотрят на него.

`__init__` переопределяйте только если нужен фоновый цикл, и вызывайте `super().__init__(bot, services)`. Образец — `TwitchFeature`: цикл стартует в `cog_load` и только когда `settings.enable_background_tasks` истинно.

## Права и сервер

Проверки `discord.py` ставятся под декоратором команды, ближе к `def`:

```python
@commands.command(name="пример", brief="только администратор")
@commands.guild_only()
@commands.has_permissions(administrator=True)
async def example(self, ctx: commands.Context[Any]) -> None:
    ...
```

Для подкоманды группы mypy в связке с `discord.py` 2.7 помечает аргумент декоратора как `Never`. На строке `@group.command(...)` стоит `# type: ignore[arg-type]`. На рантайм это не влияет; так уже сделано в `channels.py` и `twitch_alerts.py`. У группы включайте `case_insensitive=True`: флаг бота на группы сам не переходит.

Команда, которая должна молчать вне allowlist, ничего дополнительно не проверяет. Шлюз в `on_message` уже отрезает такие сообщения. Исключение — корень `канал` для администратора.

Отдельный `try` вокруг всего тела не нужен: `Feature` уже оборачивает callback. Непойманный сбой станет ответом «Произошла ошибка при выполнении команды.» и строкой в stderr. Свой текст ошибки оставляйте только когда пользователю нужно другое сообщение, и отправляйте его через `safe_reply`.

## Справка

`help_lines` по умолчанию печатает `!имя` и алиасы плюс `brief`. Свой текст нужен только если стандартной строки мало: переопределите метод. Тест `test_help_mentions_every_command_and_fits_embed` проверяет, что имя каждой команды встречается в справке её Cog и что весь текст влезает в embed (4096 символов).

## Чего не делать

- Не добавляйте команду прямо в `bot.py` и не заводите второй глобальный словарь рядом со store.
- Не импортируйте feature-модуль из ядра по имени. Иначе снова появится ручной список.
- Не кладите токен, ключ API или дамп `data/state.json` в репозиторий.
- Не копируйте большие куски референса. Поведение описано в `docs/feature-inventory.md`; реализация должна оставаться в своём слое.
