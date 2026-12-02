# Documents

Отдельный Go-сервис для метаданных и выдачи PDF по существующему контракту
`rheuma.files.grpc.v1.FilesQueryService`. Структура запуска повторяет BFF:
`cmd/server` запускает процесс, `cmd/config` загружает настройки, `app`
собирает зависимости.

Documents использует БД Files (`mis_files`) и её миграции dbmate. Из
`stored_files` он получает владельца и точную версию результата, из
`download_grants` — действующее разрешение. Право подтверждает IAM по mTLS.
Screening проверяет наличие и владение указанной версией результата. PDF
читается из закрытого SeaweedFS и передаётся через gRPC блоками до 64 КиБ.
Во время передачи решения IAM обновляются до истечения текущего разрешения.
Истечение или отзыв разрешения прекращает выдачу, файл остаётся в хранилище.

Гостевой MVP использует живую сессию владельца. Documents принимает запросы от
mTLS-клиента `bff` с `authorization: Bearer <access token>` и контекстом
субъекта и сессии. Идентификаторы сами по себе не дают доступа. При отказе
ответ скрывает наличие файла, при технической недоступности возвращается
`UNAVAILABLE`. gRPC-порт доступен только во внутренней сети Compose.

## Отчёты в основном стеке

`POST /api/v1/reports` фиксирует указанный `result_id` **и** `version` из раздела владельца. Для врачебного отчёта берутся только выбранные разделы кабинета за указанные даты. BFF встраивает шрифт с кириллицей в PDF; шаблон не меняет рекомендации, статус порогов или оговорку источника. Статус команды и сам документ — разные ресурсы.

BFF журналирует идемпотентное намерение и отправляет команду в `dev.documents.commands.v1`. Формат и ограничения — `contracts/reportwire`: AES-256-GCM со случайным nonce, идентификатор команды и топик связаны с шифротекстом. Ключ доступен только BFF и Documents. Kafka не получает браузерный токен, ссылку или открытый PDF. Documents проверяет подлинность **до** доверия субъекту/сессии; затем IAM по mTLS проверяет актуальную сессию, роль и согласие. Результат, файл (`bytea`), право владельца и состояние операции фиксируются одной транзакцией в `mis_files` до подтверждения смещения. Повторная доставка не выдаёт новый файл или ссылку. Ошибка зависимости не является разрешением. Размер PDF ограничен 512 КиБ.

Запросы BFF используют приватные `ReportDocuments` и `FilesQueryService`. Для новых отчётов на основе архива `REPORT_SOURCE_ARCHIVE_ADDR=bff:50052` включает проверку точной версии в BFF по mTLS (без передачи полей результата). Для источника Screening вместо архива оставьте эту переменную пустой и используйте защищённый `Screening.GetResult`. Старые объекты SeaweedFS сохраняют прежний путь проверки. Для новых отчётов внешний объектный сервис и Valkey не нужны.

Право владельца действует 30 дней. Ссылка выдаётся пациентом на один врачебный PDF, максимум на 24 часа и не дольше права владельца. MAC в `…/shared-report#…` отделён от ключа шифрования команд. В таблице ссылки нет bearer-токена. При погашении браузер отправляет фрагмент только в теле POST. Documents блокирует строку ссылки от конкурентного отзыва, проверяет срок, контрольную сумму и актуальное право пациента через IAM. Вход врача не требуется. Отзыв не может забрать уже скачанную копию.

Для установки с нуля `make prepare` создаёт отдельный `report-command-key` и сертификат Documents. Не перезаписывайте старые наборы ключей: для несовместимого набора используйте новый каталог. Резервируйте этот ключ вместе с БД: без него старые ссылки и ожидающие команды не восстанавливаются. За обратным прокси задайте `REPORT_PUBLIC_ORIGIN` в BFF (в Compose берётся из `NGINX_PUBLIC_ORIGIN`) для абсолютных ссылок внешних API-клиентов. Заголовкам переадресации от браузера BFF не доверяет.

Проверки на одноразовом локальном стеке: `uv run --with pypdf python services/documents/tests/report_flow.py <порт-BFF>` (проверяет также извлечение текста PDF) и `node frontend/tests/integration/reports.mjs http://localhost:<порт-фронтенда>` (Chrome). Тесты создают синтетических пациентов. Тест PostgreSQL ниже использует отдельный контейнер и динамический порт.

## Локальный стенд прежнего API

Из корня репозитория, с Docker Compose v2 и OpenSSL:

```sh
export COMPOSE_PROJECT_NAME=documents-dev
export MIS_SECRET_DIR="$PWD/.secrets/documents-dev"
export MIS_DOCUMENTS_TLS=true
make migrate
docker compose -f compose.yaml -f services/documents/compose.yaml up --build -d documents
```

Новый каталог секретов нужен, чтобы IAM, BFF, Screening и Documents получили
сертификаты от одного локального CA. Для существующего окружения можно
передать сертификаты из своего PKI. Documents нужны `ca.crt`, `tls.crt` и
`tls.key` с именем `documents` и EKU clientAuth и serverAuth.

Адрес внутри Compose — `documents:50051`. Опциональный overlay включает
PostgreSQL-режим Screening для проверки точных версий синтетических результатов.
Для проверки используйте одноразовый клиент из внутренней сети:

```sh
docker compose -f compose.yaml -f services/documents/compose.yaml \
  --profile tools build documents-smoke &&
docker compose -f compose.yaml -f services/documents/compose.yaml \
  --profile tools run --rm --no-deps documents-smoke
```

Клиент создаёт в IAM двух гостевых субъектов, записывает синтетический
результат в PostgreSQL Screening, загружает PDF в SeaweedFS и добавляет
метаданные и разрешение в БД Files. Затем он проверяет четыре сценария
через настоящий gRPC Documents:

1. Владелец получает метаданные и скачивает PDF. Клиент сравнивает все байты
   с оригиналом.
2. Другой гость получает `NOT_FOUND`.
3. Владелец с истёкшим разрешением получает `NOT_FOUND`.
4. Владелец с отозванным разрешением получает `NOT_FOUND`.

Успешный запуск выводит четыре строки `OK`. Каждый запуск создаёт новые
синтетические записи. Сценарий рассчитан на отдельный локальный проект
`documents-dev`. Проверка старого API не заменяет тест HTTP → Kafka → Documents.

Остановка стенда из того же терминала:

```sh
docker compose -f compose.yaml -f services/documents/compose.yaml down
```

### Docker Compose v1

Если доступна команда `docker-compose`, выполните из корня репозитория:

```sh
export COMPOSE_PROJECT_NAME=documents-dev
export MIS_SECRET_DIR="$PWD/.secrets/documents-dev"
export MIS_DOCUMENTS_TLS=true

sh infra/db/prepare.sh
docker-compose up -d postgres
for attempt in $(seq 1 30); do
  docker-compose exec -T postgres pg_isready -h 127.0.0.1 && break
  sleep 1
done
docker-compose exec -T postgres pg_isready -h 127.0.0.1 &&
  docker-compose run --rm --no-deps db-bootstrap &&
  sh infra/db/migrate.sh --docker "$(docker-compose ps -q postgres)" &&
  docker-compose -f compose.yaml -f services/documents/compose.yaml up --build -d documents &&
  docker-compose -f compose.yaml -f services/documents/compose.yaml \
    --profile tools build documents-smoke &&
  docker-compose -f compose.yaml -f services/documents/compose.yaml \
    --profile tools run --rm --no-deps documents-smoke
```

Для остановки этого стенда используйте `docker-compose` с теми же двумя
Compose-файлами и командой `down`.

### Ошибка DNS при сборке на Linux

Если установка зависимостей зависает после `Resolved` или сообщает о
`Temporary failure in name resolution`, а PyPI доступен с хоста, выполните:

```sh
export DOCUMENTS_BUILD_NETWORK=host
```

Затем повторите сборку стенда и `documents-smoke`. Переменная задаёт только
сеть сборки. Запущенные контейнеры используют сети Compose.

## Настройки

| Переменная | Значение по умолчанию |
| --- | --- |
| `DOCUMENTS_LISTEN` | `:50051` |
| `DOCUMENTS_DATABASE_URL` | PostgreSQL `mis_files` от `mis_files_app`, пароль из `/run/secrets/db-password` |
| `DOCUMENTS_IAM_ADDR` | `iam:50051` |
| `DOCUMENTS_IAM_TLS_NAME` | `iam` |
| `DOCUMENTS_SCREENING_ADDR` | `screening:50051` |
| `DOCUMENTS_SCREENING_TLS_NAME` | `screening` |
| `DOCUMENTS_FILER_URL` | `http://seaweedfs:8888` |
| `DOCUMENTS_TLS_DIR` | `/run/documents-tls` |

```sh
cd services/documents
go test -race ./...
go vet ./...
```

Тесты запускают внутренний gRPC-сервер по mTLS, HTTP-имитацию SeaweedFS и
тестовый IAM по gRPC. OpenSSL нужен для создания временных сертификатов.

Для проверки PostgreSQL-адаптера на временной базе с реальными миграциями
запустите из корня `sh services/documents/tests/integration.sh`.
