# CI

Workflow этого репозитория дополняет проверку `CI / test` из бота. В ветке бота файл `.github/workflows/ci.yml` на Python 3.12 выполняет `pip install -e ".[dev]"`, `pytest` и `mypy`. Этот файл здесь не заменяется.

Рядом с ним работают:

- `.github/workflows/python.yml` — pytest, mypy и аудит зависимостей, когда в дереве уже есть `pyproject.toml`, `requirements.txt` или `requirements-dev.txt`;
- `.github/workflows/security.yml` — поиск секретов и SAST на каждом pull request и на каждом push в `main`.

Оба запускаются также вручную через `workflow_dispatch`. `permissions` — только `contents: read`. Сторонние GitHub Actions не используются. По SHA коммита закреплены `actions/checkout` v7.0.1 и `actions/setup-python` v7.1.0. `continue-on-error` нигде нет.

Пока в дереве нет файлов проекта, шаги pytest, mypy и pip-audit пропускаются условием `if`. Секретный скан и SAST при этом выполняются.

## pytest и mypy

Установка повторяет CI бота. Ставится `pip==26.3.1`, затем при extra `dev` в `pyproject.toml` выполняется `pip install -e ".[dev]"`. Без этого extra ставится сам пакет, а для дерева только с requirements — `requirements.txt` и `requirements-dev.txt`. Версия Python берётся из `.python-version`, иначе 3.12, как в `tool.mypy` и в `CI / test`.

Дальше запускаются те же команды, что и в CI бота: `pytest` и `mypy`. Нет тестов или mypy находит ошибку — job падает. Оба шага выполняются и после падения соседнего шага, чтобы в логе были оба результата.

## pip-audit

`pip-audit` 2.10.1 смотрит установленное окружение (`--local --skip-editable`): зависимости бота и dev-зависимости, без самого editable-пакета `ebilbot`. Перед аудитом pip обновляется до 26.3.1, чтобы старый pip на раннере не попадал в отчёт вместо зависимостей проекта.

У pip-audit нет поля severity. Для каждой записи job читает OSV и берёт максимум из метки `database_specific.severity` и базового балла CVSS v3. Job падает на **HIGH** и **CRITICAL** (CVSS v3 от 7.0). **MODERATE** и **LOW** остаются в логе и job не роняют. Если у записи и у её алиасов нет ни метки, ни CVSS v3, job тоже падает: серьёзность неизвестна. `continue-on-error` для этого не используется.

## Секреты (gitleaks 8.30.1)

`gitleaks detect` смотрит всю историю git и файлы дерева. Job падает при любой находке (exit code 1). В логе секрет скрыт (`--redact=100`).

Правила — официальный набор gitleaks 8.30.1, скачанный по SHA коммита и проверенный по SHA-256. Сканер получает этот файл флагом `--config`. Корневой `.gitleaks.toml` на набор правил не влияет. Комментарии `gitleaks:allow` игнорируются. Архив бинарника тоже сверяется по SHA-256.

## SAST (Semgrep 1.190.0)

SAST делает Semgrep с набором `p/default`. В нём есть правила Python: `eval` (WARNING) и `subprocess` с `shell=True` (ERROR). Job падает на находках severity **ERROR** и **WARNING**. Находки INFO сборку не роняют. Чтение токена из окружения, как `os.environ["DISCORD_TOKEN"]`, этим порогом не ловится.

CodeQL для Python не включён. В `main` нет исходников Python, поэтому анализ CodeQL для этого языка роняет job без единой находки. Запрос настройки code scanning из этой среды вернул 403, подтвердить загрузку результатов CodeQL нельзя. `p/default` выполняется на каждом pull request и разберёт код бота, когда файлы Python появятся в дереве.

Запускается `semgrep scan`: исходники остаются в раннере. Метрики выключены (`--metrics=off`), движок OSS, проверка версии выключена, экспорт OpenTelemetry выключен. Токен Semgrep не задаётся. Правила скачиваются из реестра Semgrep.

## Секреты, которых у workflow быть не должно

Секреты бота живут только в `.env` на машине, где он запущен. Workflow не читает `secrets.*` и не создаёт `.env`. Не добавляйте в эти workflow и не передавайте шагам:

- `DISCORD_TOKEN`;
- `OPENWEATHER_API_KEY`;
- `TWITCH_CLIENT_ID` и `TWITCH_CLIENT_SECRET`;
- строки подключения к базе и пароли;
- OAuth-токены, персональные access token, ключи публикации пакетов;
- приватные ключи и webhook URL с секретом;
- `SEMGREP_APP_TOKEN`.

`GITHUB_TOKEN` GitHub выдаёт сам. `permissions` оставляют ему чтение содержимого репозитория. Шаги установки, тестов, mypy, аудита, gitleaks и Semgrep затирают его пустой строкой.

Workflow подписан на `pull_request`. Код из pull request выполняется без секретов репозитория. В `.env.example` значения этих переменных остаются пустыми. Строка в форме настоящего токена уронит gitleaks.

## Как добавить проверку нового пакета

Новая зависимость в `pyproject.toml` и в `requirements.txt` (для инструмента тестов — ещё в extra `dev` и в `requirements-dev.txt`) отдельного шага не требует. `pip install -e ".[dev]"` её поставит, `pytest` и `mypy` прогонят проект, `pip-audit` проверит установленное окружение.

Новый вид проверки добавляйте отдельным шагом или job: `permissions: contents: read`, только официальный action на SHA коммита, без секретов приложения. Порог падения задаётся флагом самого инструмента.
