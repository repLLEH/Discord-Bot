# Выкладка на VPS

После push в `main` workflow [Deploy](../.github/workflows/deploy.yml) ждёт, пока `CI`, `Python` и `Security` для этого коммита завершатся успешно, и только потом обновляет бота на VPS. Pull request этот workflow не запускает, поэтому ключ SSH из секретов туда не попадает.

Токен Discord и ключи API в Actions не передаются. Они лежат в `/opt/ebilbot/.env` на сервере. Каталог `data/` workflow не перезаписывает: там `state.json` с журналом, каналами и подписками Twitch.

Ручной запуск (`workflow_dispatch`) тоже идёт только с `main`. Он заново выполняет `pytest` и `mypy`, затем выкладывает код. Секретный скан и SAST при ручном запуске не повторяются: их по-прежнему делает workflow `Security`.

## Что нужно на сервере один раз

Команды ниже рассчитаны на Ubuntu. Пользователь выкладки — `ebilbot`, каталог — `/opt/ebilbot`. Другой пользователь или каталог (`/opt/...` или `/srv/...`) потребуют тех же путей в sudoers и в секрете `VPS_APP_DIR`.

```bash
sudo apt-get update
sudo apt-get install -y python3 python3-venv python3-pip sudo rsync openssh-server curl tar unzip
sudo useradd --create-home --shell /bin/bash ebilbot
sudo mkdir -p /opt/ebilbot
sudo chown ebilbot:ebilbot /opt/ebilbot
```

Нужен Python 3.11 или новее и Java 17 или новее для Lavalink. Если Java 17+ ещё нет, выкладка скачивает JRE 21 в `/opt/ebilbot/.java` и `start.sh` берёт `$APP_DIR/.java/bin/java`. Системный пакет `openjdk-17-jre-headless` тоже подходит. YouTube для поиска `!play` ещё нужен Deno 2.3 или новее: выкладка ставит его в `/opt/ebilbot/.deno`, unit добавляет этот каталог в `PATH`. `curl` нужен установщику Deno, загрузке JRE и `Lavalink.jar`. `tar` распаковывает JRE. `unzip` желателен; если его нет, архив Deno распаковывает `python3`. Если YouTube с адреса сервера отвечает проверкой «я не бот», положите Netscape cookies в `/opt/ebilbot/youtube-cookies.txt`, режим `600`. Путь можно прописать в `YOUTUBE_COOKIES`; если переменная пуста, бот сам возьмёт `youtube-cookies.txt` из каталога службы. Файлу достаточно быть читаемым: unit бота смонтирован только для чтения, кроме `data/`, и yt-dlp получает временную копию. Файл не копируется с машины разработчика и `rsync --delete` его не удаляет. Каталог `/opt/ebilbot/lavalink` тоже не копируется и не удаляется: там jar и плагины. Шаблон `deploy/lavalink/application.yml` копируется вместе с кодом. Lavalink для YouTube ходит на `https://cipher.kikkia.dev/` за расшифровкой подписи; исходящий HTTPS туда должен быть открыт. На VPS с 2 ГиБ RAM и 3 ГиБ swap не поднимайте `-Xmx` выше `384m`. Вход по паролю для этой учётной записи лучше выключить (`PasswordAuthentication no` в sshd): workflow ходит только по ключу.

Файл окружения создаётся на сервере, не в git и не в секретах Actions. Скопируйте `.env.example` из своего клона в `/opt/ebilbot/.env`, заполните его и оставьте режим `600`. Если примера на сервере ещё нет, первый прогон скопирует код, не найдёт `.env` и остановится до `systemctl`. После этого на сервере уже лежит `.env.example`:

```bash
sudo -u ebilbot cp /opt/ebilbot/.env.example /opt/ebilbot/.env
sudo chmod 600 /opt/ebilbot/.env
```

`DISCORD_TOKEN` обязателен. `DATA_PATH` оставьте `data/state.json`: служба может писать только в `/opt/ebilbot/data`. `LAVALINK_PASSWORD` нужен голосу: если строки нет или она пустая, выкладка допишет случайный пароль и не печатает его. `YOUTUBE_COOKIES` необязателен; если задан, путь должен быть читаем пользователю службы и не лежать только в домашнем каталоге. Повторите workflow Deploy, когда файл заполнен.

Отдельный ключ для Actions, на своей машине:

```bash
ssh-keygen -t ed25519 -f ebilbot_deploy -N ""
```

Публичную часть (`ebilbot_deploy.pub`) положите в `/home/ebilbot/.ssh/authorized_keys`. Приватную часть целиком, вместе со строками `BEGIN` и `END`, положите в секрет `VPS_SSH_KEY`. В репозиторий и в чат этот файл не кладите.

Отпечаток сервера, который workflow будет сверять:

```bash
ssh-keyscan -p 22 -H 203.0.113.10
```

Вместо `203.0.113.10` подставьте адрес своего VPS. Весь вывод — секрет `VPS_KNOWN_HOSTS`.

Права на установку unit и перезапуск, без пароля и без остальных команд. Файл `/etc/sudoers.d/ebilbot`, режим `440`:

```
ebilbot ALL=(root) NOPASSWD: /usr/bin/install -m 644 -o root -g root -T /opt/ebilbot/deploy/ebilbot.service.rendered /etc/systemd/system/ebilbot.service
ebilbot ALL=(root) NOPASSWD: /usr/bin/install -m 644 -o root -g root -T /opt/ebilbot/deploy/ebilbot-lavalink.service.rendered /etc/systemd/system/ebilbot-lavalink.service
ebilbot ALL=(root) NOPASSWD: /usr/bin/systemctl daemon-reload
ebilbot ALL=(root) NOPASSWD: /usr/bin/systemctl enable --now ebilbot-lavalink.service
ebilbot ALL=(root) NOPASSWD: /usr/bin/systemctl restart ebilbot-lavalink.service
ebilbot ALL=(root) NOPASSWD: /usr/bin/systemctl is-active --quiet ebilbot-lavalink.service
ebilbot ALL=(root) NOPASSWD: /usr/bin/systemctl enable --now ebilbot.service
ebilbot ALL=(root) NOPASSWD: /usr/bin/systemctl restart ebilbot.service
ebilbot ALL=(root) NOPASSWD: /usr/bin/systemctl is-active --quiet ebilbot.service
```

Проверка синтаксиса: `sudo visudo -cf /etc/sudoers.d/ebilbot`. Если `VPS_APP_DIR` не `/opt/ebilbot`, в первой строке замените оба пути. Имя `ebilbot` в начале строк — это `VPS_USER`. Строки для `ebilbot-lavalink` нужны, чтобы Lavalink работал как системная служба. Пока их нет, выкладка поднимает тот же процесс без нового sudo.

Unit в репозитории — `deploy/ebilbot.service` и `deploy/ebilbot-lavalink.service`. На сервер они попадают уже с подставленными пользователем и каталогом. Для ручной установки те же заглушки заменяют сами, как в README. Процессы запускаются как `VPS_USER`, не как root. `EnvironmentFile` указывает на `.env`. Stdout и stderr идут в журнал. После пяти неудачных стартов за пять минут systemd перестаёт перезапускать службу. Сброс лимита: `systemctl reset-failed ebilbot` и `systemctl reset-failed ebilbot-lavalink`.

## Секреты Actions

Репозиторий → Settings → Secrets and variables → Actions. Значения в workflow не печатаются.

| Секрет | Обязателен | Смысл |
| --- | --- | --- |
| `VPS_HOST` | да | Имя хоста или IPv4. Без схемы и без пользователя |
| `VPS_USER` | да | Учётная запись на VPS, строчными буквами. Не root |
| `VPS_SSH_KEY` | да | Приватный ключ выкладки |
| `VPS_KNOWN_HOSTS` | да | Вывод `ssh-keyscan` |
| `VPS_PORT` | нет | Порт SSH. Пустое значение — 22 |
| `VPS_APP_DIR` | нет | Каталог бота. Пустое значение — `/opt/ebilbot` |

Пока обязательных секретов нет, job `VPS` падает до SSH и сервер не трогает. `CI`, `Python` и `Security` от этого не зависят.

Не создавайте секреты `DISCORD_TOKEN`, `TWITCH_CLIENT_ID`, `TWITCH_CLIENT_SECRET` для этого workflow.

## Что делает выкладка

1. Job `Checks` на push ждёт успешные прогоны `CI`, `Python` и `Security` этого коммита. Падение или таймаут в 25 минут отменяет выкладку.
2. На сервере сохраняются текущие `.env` и `data/`.
3. `rsync` обновляет код. `.env`, `data/`, `.venv/`, `.deno/`, `.java/`, корневой `lavalink/`, `youtube-cookies.txt` и `.git/` не копируются и флагом `--delete` не удаляются. Каталог `deploy/lavalink/` копируется: там `application.yml` и `start.sh`.
4. Если после копирования `.env` отличается от сохранённого, скрипт возвращает серверную копию и не перезапускает бота. Для `data/` выкладка останавливается только если каталог или сохранённый файл пропал: работающий бот может переписать `state.json` между backup и apply.
5. Ставится virtualenv и `requirements.txt`, pip закреплён на `26.3.1`. Если Deno 2.3+ ещё нет в `.deno/bin`, скрипт ставит его туда: через установщик Deno при наличии `unzip`, иначе через zip и `python3`. Если Java 17+ нет ни в `.java/bin`, ни в `PATH`, скрипт скачивает JRE 21 в `.java/`. Конфиг копируется из `deploy/lavalink/application.yml` в `lavalink/`. Если `Lavalink.jar` ещё нет, скрипт скачивает релиз 4.3.0 в `lavalink/`.
6. Unit бота копируется в `/etc/systemd/system/` по уже выданным sudoers. Если sudoers разрешает unit Lavalink, служба `ebilbot-lavalink` ставится так же. Если этой строки в sudoers ещё нет, выкладка запускает Lavalink от пользователя бота через `ensure-running.sh` и ставит в crontab `@reboot` плюс проверку раз в минуту: SSH-сессия иначе может закрыть процесс. Job падает, если Lavalink не отвечает на `127.0.0.1:2333` или бот не active.

Журнал служб на сервере: `journalctl -u ebilbot.service -n 40 --no-pager` и `journalctl -u ebilbot-lavalink.service -n 40 --no-pager`. В лог Actions он не копируется.
