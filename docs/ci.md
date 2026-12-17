# CI

Workflow-файлы: `.github/workflows/ci.yml` и `.github/workflows/security.yml`. Они запускаются на каждом pull request, на каждом push в `main` и вручную через `workflow_dispatch`.

`permissions` у обоих workflow — только `contents: read`. Сторонние GitHub Actions не используются. Закреплены по SHA коммита официальные `actions/checkout` (v7.0.1), `actions/setup-node` (v7.2.0) и `actions/setup-python` (v7.1.0). Рядом с SHA в workflow указана версия.

`continue-on-error` нигде нет. Пока в каталоге пакета нет `package.json`, шаги Node пропускаются условием `if`, и workflow остаётся зелёным: шаг в этом прогоне отсутствует, ошибка не скрывается. Секретный скан и SAST выполняются на каждом pull request.

## Что делает каждая проверка

### Установка, типы, сборка и тесты

Job в `ci.yml` смотрит матрицу `package_dir`. Сейчас в ней только корень репозитория (`.`).

Если `package.json` есть:

- Установка: `npm ci`, когда рядом лежит `package-lock.json` или `npm-shrinkwrap.json`. Иначе `npm install`. Версия Node читается из `.nvmrc` или `.node-version` в каталоге пакета, затем из корня репозитория. Если файла нет, используется Node 22.
- Проверка типов: `npm run typecheck`, иначе `npm run type-check`, иначе `tsc --noEmit`, если есть `tsconfig.json` и локально установлен TypeScript. Для чистого JavaScript без этих файлов компилятор не запускается.
- Сборка: `npm run build`, если такой скрипт объявлен.
- Тесты: `npm test`. Нет скрипта `test` — job падает. У бота здесь должны запускаться модульные тесты реестра команд.

Шаги, которые выполняют код пакета, очищают `GITHUB_TOKEN`, `GH_TOKEN`, `NPM_TOKEN` и `NODE_AUTH_TOKEN`, чтобы скрипт установки не увидел токен раннера.

### npm audit

Отдельный шаг после установки. Он выполняется и тогда, когда проверка типов или тесты уже упали, и сам роняет job при своей ошибке.

`npm audit --audit-level=high` падает на уязвимостях **high** и **critical**, включая devDependencies. Порог задан этим флагом. Уровни moderate, low и info остаются в отчёте и job не роняют. `continue-on-error` для аудита не используется. Команде нужен lockfile: его даёт `npm ci` или создаёт `npm install`.

### Секреты (gitleaks 8.30.1)

`gitleaks detect` смотрит всю историю git и файлы дерева. Job падает при любой находке (exit code 1). В логе секрет скрыт (`--redact=100`).

Правила — официальный набор gitleaks 8.30.1, скачанный по SHA коммита и проверенный по SHA-256. Сканер получает этот файл флагом `--config`. Корневой `.gitleaks.toml` на набор правил не влияет. Комментарии `gitleaks:allow` игнорируются. Архив бинарника тоже сверяется по SHA-256.

### SAST (Semgrep 1.190.0)

SAST делает Semgrep с набором `p/default`. В нём есть правила JavaScript и TypeScript: например, `eval` (WARNING) и `child_process` с внешним вводом (ERROR). Job падает на находках severity **ERROR** и **WARNING**. Находки INFO сборку не роняют.

Набор `p/javascript` эти правила не включает, поэтому в workflow указан `p/default`.

CodeQL для JavaScript/TypeScript не включён: в репозитории нет исходников JS/TS, язык GitHub не определён, и этот анализатор здесь не к чему применить. `p/default` разберёт код бота, когда файлы JS/TS появятся в дереве.

Запускается `semgrep scan`: исходники остаются в раннере. Метрики выключены (`--metrics=off`), движок OSS, проверка версии выключена, экспорт OpenTelemetry выключен. Токен Semgrep не задаётся. Правила скачиваются из реестра Semgrep.

## Секреты, которых у workflow быть не должно

Эти workflow не читают `secrets.*`. Не добавляйте в них и не передавайте шагам:

- токен бота Discord;
- client secret приложения Discord;
- ключи сторонних API (погода, Twitch и любые другие);
- строки подключения к базе и пароли;
- OAuth-токены, персональные access token, ключи npm для публикации;
- приватные ключи и webhook URL с секретом;
- `SEMGREP_APP_TOKEN`.

`GITHUB_TOKEN` GitHub выдаёт сам. `permissions` оставляют ему чтение содержимого репозитория. Шаги, которые ставят зависимости, гоняют тесты, сканируют секреты или запускают Semgrep, затирают его пустой строкой.

Workflow подписан на `pull_request`. Код из pull request выполняется без секретов репозитория. В примерах и `.env.example` пишите слова вроде `your_bot_token_here`. Строка в форме настоящего токена уронит gitleaks.

## Как добавить проверку нового пакета

Новая зависимость в уже подключённом `package.json` отдельного шага не требует. `npm ci` её поставит, `npm test` прогонит тесты, `npm audit` проверит lockfile.

Новый каталог со своим `package.json` добавьте в матрицу `package_dir` в `.github/workflows/ci.yml`. Для npm workspace оставьте один элемент `"."`: корневой `npm test` должен запускать тесты всех пакетов workspace. Отдельный `npm ci` в каждом каталоге workspace сломает общий lockfile.

В новом каталоге нужен скрипт `test`. Для TypeScript нужен `typecheck`, `type-check` или `tsconfig.json` вместе с devDependency `typescript`. Версию Node задаёт `.nvmrc` или `.node-version`, иначе остаётся Node 22.

Новый вид проверки (линтер, лицензии) добавляйте отдельным шагом или job: `permissions: contents: read`, только официальный action на SHA коммита, без секретов приложения. Порог падения задаётся флагом самого инструмента.
