# Ebilvil Discord bot

Русскоязычный Discord-бот для сервера Ebilvil. Он отвечает на команды с префиксом `!`: время, погода, котировки, радио в голосовом канале, уведомления о стримах Twitch и список каналов, в которых боту можно писать.

Поведение собрано по [BasyaGG/DiscordEbilBot](https://github.com/BasyaGG/DiscordEbilBot). Код разложен по модулям `ebilbot/`: новую команду добавляют отдельным файлом, ядро (`ebilbot/bot.py`) для этого не переписывают. Библиотека — `discord.py` 2.x (сейчас 2.7).

## Требования

- Python 3.11 или новее
- Токен приложения Discord и включённые intents **Message Content** и **Server Members** в [портале разработчика](https://discord.com/developers/applications). Второй нужен журналу: без него Discord не присылает вход, выход и смену ника или ролей
- Для `!погода` — ключ OpenWeatherMap
- Для `!twitch` — `TWITCH_CLIENT_ID` и `TWITCH_CLIENT_SECRET` приложения на [dev.twitch.tv](https://dev.twitch.tv/console)
- Для радио — `ffmpeg` в `PATH`. Пакеты `PyNaCl` и `davey` ставятся вместе с зависимостями: без `davey` discord.py 2.7 не поднимает голос

Права бота на сервере: View Channels, Send Messages, Embed Links, Read Message History, Add Reactions, Connect, Speak.

## Настройка

Секреты живут только в локальном `.env`. В git попадает образец без значений.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Откройте `.env` и заполните его по образцу из `.env.example`. Реальные токены в репозиторий не кладите.

| Переменная | Обязательна | Смысл |
| --- | --- | --- |
| `DISCORD_TOKEN` | да | Токен бота. Пустое значение останавливает процесс |
| `OPENWEATHER_API_KEY` | для погоды | Ключ OpenWeatherMap |
| `TWITCH_CLIENT_ID` | для Twitch | Client ID приложения Twitch |
| `TWITCH_CLIENT_SECRET` | для Twitch | Client secret, grant `client_credentials` |
| `COMMAND_PREFIX` | нет | Префикс, по умолчанию `!` |
| `TIMEZONE` | нет | Зона IANA для `!время` и суток в прогнозе, по умолчанию `Europe/Minsk` |
| `DATA_PATH` | нет | Файл состояния, по умолчанию `data/state.json` |
| `TWITCH_POLL_MINUTES` | нет | Период опроса стримов, по умолчанию `2` |
| `CRYPTO_CACHE_SECONDS` | нет | Кэш котировок, по умолчанию `60` |
| `RADIO_STABILIZE_SECONDS` | нет | Ожидание, пока поток заиграет, по умолчанию `4` |
| `RADIO_STOP_SECONDS` | нет | Пауза после остановки FFmpeg, по умолчанию `2` |
| `LOG_LEVEL` | нет | Уровень логов, по умолчанию `INFO` |

Каталог `data/` и файл `.env` в `.gitignore`. Подписки Twitch, список каналов и настройки журнала сервера сохраняются между перезапусками.

## Запуск

```bash
python -m ebilbot
```

После `pip install` доступна и команда `ebilbot`. Остановка — обычный сигнал терминала: процесс закрывает HTTP-сессию и цикл Twitch.

Проверка без Discord:

```bash
pip install -e ".[dev]"
pytest
mypy
```

## Команды

Префикс по умолчанию `!`. Регистр имени команды не важен (`!ПОГОДА` и `!погода` — одна команда). Полный текст с алиасами показывает `!помощь`.

| Команда | Что делает |
| --- | --- |
| `!помощь` | Справка по зарегистрированным командам |
| `!время` | Текущее время в `TIMEZONE` |
| `!привет`, `!пока` | Короткое приветствие и прощание |
| `!погода` | Прогноз на сегодня и завтра: Москва, Краснодар, Киев, Львов |
| `!погода <город>` | Прогноз для города. Сокращения: `спб`, `питер`, `екб`, `мск` |
| `!крипта` | BTC.D, ссылка на NASDAQ, BTC, ETH, CRV |
| `!крипта btc eth` | Выбранные символы через CoinPaprika |
| `!poll 100` | Случайное целое от 1 до указанного числа (максимум 1000000) |
| `!join`, `!leave`, `!stop` | Зайти в голосовой канал автора, выйти, остановить звук |
| `!radio` | Первая доступная станция из DFM, Europa Plus, Radio Record |
| `!radio_select` | Список станций или запуск одной: `dfm`, `europa`, `record`, `bluford`, `mayak` |
| `!radio_simple`, `!radio_fix` | DFM без перебора и Radio Record через Opus |
| `!radio_debug`, `!radio_test` | Проверка настроек FFmpeg и тестовых потоков |
| `!twitch добавить <канал>` | Следить за стримом и писать в этот канал, когда он начнётся. Администраторы |
| `!twitch список` | Текущие подписки |
| `!канал добавить` | Отвечать только в выбранных каналах. Пустой список — все каналы. Администраторы |
| `!лог канал` | Куда писать события сервера. Без аргумента берётся текущий канал. Администраторы |
| `!лог включить <тип>` | Включить один тип, `все` или `all`. Администраторы |
| `!лог выключить <тип>` | Выключить тип, `все` или `all`. Администраторы |
| `!лог список` | Канал журнала и состояние каждого типа |
| `!лог сброс` | Убрать канал журнала. Включённые типы при этом остаются. Администраторы |
| `!тест`, `!кэш`, `!обновить` | Проверка API, размер кэша, сброс кэша. Администраторы |

У команд есть английские алиасы: `!time`, `!hello`, `!bye`, `!weather`, `!crypto`, `!рандом`, `!help`, `!log`, а у групп — `add`, `remove`, `list`, `reset`, `message`, `on`, `off`, `channel`.

Журнал по умолчанию молчит: канал не задан и все типы выключены. Переключатели лежат в `data/state.json` у гильдии, в поле `audit`, и меняются командами выше, без правки кода. События из самого канала журнала не пишутся туда же.

Ключи типов: `member_join`, `member_leave`, `member_update`, `member_ban`, `member_unban`, `message_delete`, `message_edit`, `message_bulk_delete`, `channel_create`, `channel_delete`, `channel_update`, `thread_create`, `thread_delete`, `thread_update`, `role_create`, `role_delete`, `role_update`, `voice_join`, `voice_leave`, `voice_move`, `guild_update`, `emoji_update`, `invite_create`, `invite_delete`. В `!лог включить` можно передать ключ или короткий алиас, например `вход` или `delete`. `!лог список` показывает ключ и русское имя. `member_update` — это смена ника и ролей. Бан дополнительно присылает `member_leave`, если этот тип тоже включён. Mute и deafen в том же голосовом канале не считаются переходом.

## Документация

Устройство кода и то, как добавить команду, не трогая ядро:

- [docs/architecture.md](docs/architecture.md) — слои, реестр feature, поток сообщения
- [docs/adding-a-feature.md](docs/adding-a-feature.md) — новый файл в `ebilbot/features/` и декоратор `@registry.feature`

Остальное собрано в [docs/README.md](docs/README.md): инвентарь референса, окружение и соглашения.
