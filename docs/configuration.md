# Конфигурация, секреты и запуск

Секреты читаются только из окружения. Файл `.env` в git не входит (см. `.gitignore`). В репозитории лежит `.env.example` с пустыми значениями.

`Settings.__repr__` не печатает токен и ключи. Не логируйте `settings.discord_token`, query-параметр `appid` и заголовок `Authorization`.

## Переменные

| Переменная | Обязательна | По умолчанию | Смысл |
| --- | --- | --- | --- |
| `DISCORD_TOKEN` | да, иначе процесс завершается с кодом 1 | пусто | Токен бота |
| `OPENWEATHER_API_KEY` | для `!погода` и части `!тест` | пусто | Ключ OpenWeatherMap |
| `TWITCH_CLIENT_ID` | для Twitch, вместе с секретом | пусто | Приложение на dev.twitch.tv |
| `TWITCH_CLIENT_SECRET` | для Twitch | пусто | Client credentials, не пользовательский OAuth |
| `COMMAND_PREFIX` | нет | `!` | Префикс. Регистр префикса важен, регистр имени команды — нет |
| `TIMEZONE` | нет | `Europe/Minsk` | Зона IANA для `!время` и границ суток в прогнозе |
| `DATA_PATH` | нет | `data/state.json` | Файл состояния. Каталог `data/` в gitignore |
| `TWITCH_POLL_MINUTES` | нет | `2` | Период опроса стримов, минимум 1 |
| `CRYPTO_CACHE_SECONDS` | нет | `60` | TTL котировки |
| `RADIO_STABILIZE_SECONDS` | нет | `4` | Сколько ждать, пока поток реально заиграет |
| `RADIO_STOP_SECONDS` | нет | `2` | Пауза после `stop()` перед следующим FFmpeg |
| `YOUTUBE_COOKIES` | нет | пусто | Путь к Netscape `cookies.txt` для YouTube. Файл не логируется и в `repr` не попадает |
| `LOG_LEVEL` | нет | `INFO` | Уровень `logging` |

Неизвестная `TIMEZONE` или нечисловой интервал дают `SystemExit(2)` и сообщение в лог, без частичного старта.

`CLIENT_ID` из `.env.example` референса сюда не переносился: код референса его не читал.

## Discord

1. Приложение на https://discord.com/developers/applications, бот, токен в `DISCORD_TOKEN`.
2. Включить привилегированные intents **Message Content** и **Server Members**. Без первого префиксные команды не видят текст. Без второго не приходят вход, выход и обновление участника (`member_join`, `member_leave`, `member_update`). В коде включены `Intents.default()`, `message_content` и `members`. Бан и разбан идут через intent `moderation`, он уже входит в `default()`. Голос, каналы, роли, эмодзи и приглашения тоже приходят со стандартным набором.
3. Пригласить бота на сервер с правами: View Channels, Send Messages, Embed Links, Read Message History, Add Reactions, Connect, Speak.

Slash-команды не регистрируются. Пользователи пишут `!помощь`.

`!канал система` задаёт текстовый канал служебных ответов: ошибки команд уходят туда, а в канале, где написали команду, остаётся короткая отсылка. `!канал радио` ограничивает `!радио` и остальные голосовые команды одним текстовым каналом. `!канал очистка` удаляет собственные ответы бота в обычных каналах через заданные секунды. Журнал, панель с кнопками и уведомления Twitch не удаляются. Те же три настройки есть в разделе «Бот» у `!панель`.

Радио и `!play`: бот должен иметь право Speak в голосовом канале. Если он заходит и молчит, проверьте `ffmpeg` в `PATH`, версию `davey` и что с VPS открыт исходящий UDP к голосовым серверам Discord. Мёртвая станция обрывается примерно за 10 секунд и бот пробует следующую.

Голос: на машине должен быть исполняемый файл `ffmpeg` в `PATH`. Библиотеки `PyNaCl` и `davey` ставятся из `requirements.txt`. Без `davey` discord.py 2.7 отказывается поднимать voice (`davey library needed in order to use voice`). `davey` закреплён как `>=0.1.7,<0.2`: discord.py 2.7.1 не вызывает `prepare_transition` у `davey` 0.2, сессия шифрования не готова, и слушатели не слышат звук при любых правах бота. Права администратора это не обходят.

`!play` принимает ссылку только с YouTube, SoundCloud, Bandcamp, Vimeo и Twitch либо название. Ссылку Discord в `<...>` и адрес с `www.` без схемы бот нормализует. Название сначала ищется на YouTube, если YouTube отказал — на SoundCloud. Spotify в список не входит: его поток защищён и по ссылке не воспроизводится. Трек SoundCloud с пометкой DRM бот тоже не включает и пишет об этом в чат. Если уже играет трек, новый запрос встаёт в очередь. Ссылка на плейлист YouTube, сет SoundCloud, альбом Bandcamp или альбом Vimeo добавляет до 50 треков. `!очередь`, `!пропустить`, `!убрать`, `!очистить`, `!перемешать`, `!сейчас`, `!пауза` и `!продолжить` управляют очередью. `!плеер` открывает отдельную панель с теми же действиями и кнопками громкости. `!громкость` без числа показывает уровень, `!громкость 40` ставит его от 0 до 100. Уровень хранится у гильдии и применяется к PCM-потоку `!play` и к радио, которое идёт через PCM. Opus-радио громкость не меняет, пока поток не переключится на PCM. `!stop` останавливает звук и очищает очередь. Если очередь пуста и две минуты ничего не играет, бот выходит из голосового канала.

YouTube для `!play` требует сразу несколько вещей. На машине стоит `ffmpeg`. В окружении бота стоит `yt-dlp[default]`, вместе с ним пакет `yt-dlp-ejs`. В `PATH` процесса есть Deno 2.3 или новее: одного Node по умолчанию yt-dlp не включает. Служба systemd видит Deno только из каталога бота `.deno/bin`, потому что `ProtectHome=true` и в unit задан свой `PATH`. Нужен исходящий HTTPS к YouTube. После разбора страницы бот не отдаёт `ffmpeg` прямую ссылку googlevideo: `ffmpeg` на такой URL часто получает 403. Аудио качает `yt-dlp` и пишет в stdin `ffmpeg`.

С адреса VPS YouTube может ответить «Sign in to confirm you’re not a bot» даже при Deno и EJS. Тогда экспортируют cookies браузера в Netscape-файл на сервере, ставят режим `600`, прописывают путь в `YOUTUBE_COOKIES` и перезапускают бота. Файл держат в каталоге бота, например `/opt/ebilbot/youtube-cookies.txt`: домашний каталог службе закрыт. Cookies не кладут в git, в Actions и в чат. Пока файла нет, прямая ссылка YouTube получает отказ с этой причиной, а поиск по названию пробует SoundCloud.

## Внешние API

- Погода: `https://api.openweathermap.org/data/2.5/forecast`, `units=metric`, `lang=ru`.
- Котировки: CoinPaprika `tickers`, `search`, `global`. Ключ не нужен.
- NASDAQ: запроса цены нет, только ссылка TradingView. Так мы не повторяем запасное «выдуманное» число из `bot_backup.py`.
- Twitch: `POST https://id.twitch.tv/oauth2/token` с `grant_type=client_credentials`, затем Helix. Токен живёт в памяти. При ответе 401 клиент запрашивает новый и повторяет вызов один раз.

## Запуск

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# заполнить .env локально
python -m ebilbot
```

Тот же вход: скрипт `ebilbot` после установки пакета. Разработка:

```bash
pip install -e ".[dev]"
pytest
mypy
```

Проверки CI — workflow `.github/workflows/ci.yml`: Python 3.12, `pytest`, `mypy`. Выкладка на VPS описана в [deploy.md](deploy.md).

Процесс один. Остановка — сигнал терминала; `EbilBot.close` закрывает HTTP-сессию, `cog_unload` отменяет цикл Twitch. Unit — `deploy/ebilbot.service`: `WorkingDirectory` на каталог бота, `ExecStart` на `python` из `.venv` с `-m ebilbot`, `EnvironmentFile` на `.env` вне git, `PATH` с `.deno/bin`, stdout и stderr в журнал. Ручная установка описана в README: сначала заменить заглушки `@APP_USER@`, `@APP_GROUP@` и `@APP_DIR@`, затем копирование в `/etc/systemd/system`, `daemon-reload`, `enable`, `start`. Выкладка на VPS подставляет те же заглушки сама. Журнал: `journalctl -u ebilbot -e`. Сброс лимита перезапусков: `systemctl reset-failed ebilbot`.

Каталог `data/` должен быть доступен на запись тому пользователю, под которым запущен процесс. Файл можно удалить: бот начнёт с пустых подписок и разрешённых «всех каналов».
