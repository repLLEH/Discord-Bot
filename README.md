# Ebilvil Discord bot

Русскоязычный Discord-бот: время, погода, котировки, радио в голосовом канале, уведомления Twitch и ограничение по каналам. Поведение собрано по [BasyaGG/DiscordEbilBot](https://github.com/BasyaGG/DiscordEbilBot) и разложено по модулям, чтобы новую команду можно было добавить отдельным файлом.

Команды по-прежнему с префиксом `!`. Библиотека — `discord.py` 2.x (сейчас 2.7), язык — Python 3.11+.

## Возможности

- `!помощь` — справка собирается из зарегистрированных команд
- `!время`, `!привет`, `!пока`
- `!погода` и `!погода <город>` (сокращения: спб, питер, екб, мск)
- `!крипта` и `!крипта btc eth` — CoinPaprika, плюс BTC.D и ссылка на NASDAQ
- `!poll 100` / `!рандом 100`
- `!join`, `!radio`, `!radio_select`, `!stop`, `!leave`
- `!twitch добавить <канал>` — оповещение, когда стрим начинается (администраторы)
- `!канал добавить` — отвечать только в выбранных каналах (администраторы)
- `!тест`, `!кэш`, `!обновить` — диагностика API (администраторы)

Подробный список, включая то, что взято из старого `bot_backup.py`, а что намеренно не переносилось, лежит в [docs/feature-inventory.md](docs/feature-inventory.md).

## Запуск

Нужны Python 3.11+, токен бота и, для голоса, `ffmpeg` в `PATH`.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
python -m ebilbot
```

В портале Discord включите intent **Message Content**. Куда класть ключи и какие права выдать боту: [docs/configuration.md](docs/configuration.md). Файл `.env` и каталог `data/` в git не коммитятся.

## Разработка

Как устроен реестр и как добавить команду, не трогая ядро: [docs/adding-a-feature.md](docs/adding-a-feature.md). Остальная документация — в [docs/README.md](docs/README.md).

```bash
pip install -e ".[dev]"
pytest
mypy
```
