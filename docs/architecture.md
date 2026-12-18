# Архитектура

Бот собирается из независимых feature-модулей. Ядро не знает список команд: оно находит классы, которые сами зарегистрировались, и отдаёт им общие сервисы.

```
python -m ebilbot
        │
        ▼
ebilbot/__main__.py      load_dotenv, Settings.from_env, EbilBot.run
        │
        ▼
ebilbot/bot.py           intents, prefix, on_message, on_command_error
        │
        ├─ ebilbot/services.py     Settings, HTTP, StateStore, кэш, клиенты API
        ├─ ebilbot/access.py       можно ли выполнить команду в этом канале
        └─ ebilbot/features/       discover_features() импортирует каждый модуль
                │
                ▼
        @registry.feature
        class SomethingFeature(Feature)   discord.py Cog
                │
                ├─ ebilbot/domain/         чистые функции, их тестируют без Discord
                └─ ebilbot/integrations/   HTTP к OpenWeather, CoinPaprika, Twitch
```

## Слои

| Путь | Ответственность |
| --- | --- |
| `ebilbot/bot.py` | Клиент Discord, шлюз каналов, русские ответы на ошибки команд |
| `ebilbot/registry.py` | Базовый класс `Feature` и `FeatureRegistry` |
| `ebilbot/features/` | Команды. Один файл — одна область, не «ещё один god-file» |
| `ebilbot/domain/` | Правила без сети и без Discord: кубик, прогноз, символы, каталог радио, разбор URL Twitch, фильтр журнала, кнопки панели |
| `ebilbot/integrations/` | Сетевые клиенты |
| `ebilbot/store.py` | JSON `data/state.json`: allowlist каналов, подписки Twitch и настройки журнала (`audit`) |
| `ebilbot/cache.py` | TTL-кэш котировок в памяти |
| `ebilbot/config.py` | `Settings`. Секреты не попадают в `repr` |
| `ebilbot/http_client.py` | Один `aiohttp.ClientSession` на процесс |
| `ebilbot/helptext.py` | Текст `!помощь` из `brief` загруженных feature |

`Feature` — это `commands.Cog`. Команды остаются обычными prefix-командами `discord.py`, чтобы поведение совпало с референсом. Отдельный фреймворк команд не вводился.

## Реестр

`ebilbot/features/__init__.py` → `discover_features()` обходит пакет через `pkgutil` и импортирует каждый модуль, чьё имя не начинается с `_`. Импорт выполняет `@registry.feature` на классе. `FeatureRegistry.load` создаёт экземпляр с `(bot, services)` и вызывает `bot.add_cog`.

Порядок в справке задаёт поле `order`, а не порядок файлов на диске.

Глобальный `registry` в `ebilbot/registry.py` — для встроенных feature. Тест расширения создаёт свой `FeatureRegistry()`, чтобы пример не прилипал к продуктовому списку команд.

## Поток сообщения

1. Сообщения других ботов игнорируются.
2. Если текст начинается с префикса, `get_context` разбирает команду.
3. `command_allowed` смотрит allowlist. Пустой список — можно везде. Администратор всегда проходит, если корень команды — `канал`, даже из «закрытого» канала.
4. Чужой канал: команда молча отбрасывается, ошибки «неизвестная команда» нет.
5. Упоминание бота в разрешённом канале получает реакцию 👋.
6. Дальше обычный `process_commands`.

Неизвестная команда, нет прав, нет аргумента, команда только для сервера — ответы в `ebilbot/phrases.py`, обработчик `EbilBot.on_command_error`. Непойманное исключение в теле команды ловит оболочка `ebilbot/command_guard.py`: в журнал уходят тип и traceback, в чат — `phrases.ERROR`, процесс остаётся жить. Сбой `reply` логируется отдельно и наружу не летит.

## Состояние

`StateStore` пишет JSON атомарно: временный файл и `Path.replace`. Битый файл не роняет процесс, бот стартует с пустым состоянием и пишет об этом в лог.

Кэш котировок в файл не входит. `!обновить` очищает только его. Подписки Twitch и каналы остаются.

Фоновый цикл Twitch живёт в `TwitchFeature`: `tasks.loop` создаётся в `__init__`, стартует в `cog_load`, если `enable_background_tasks` истинно. Тесты передают `False`, чтобы не оставлять висящую задачу.

## Почему не один Cog на весь бот

Референс — один модуль, где радио, погода и Twitch делят глобальные словари. Новая команда там правит тот же файл и легко ломает соседний обработчик. Здесь новая область — новый модуль в `features/`. Общие вещи (HTTP, диск, настройки) приходят через `self.services`, а не через глобальные переменные модуля команд.
