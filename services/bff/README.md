# BFF Service

Проект организован по принципу **монорепы**. Все сервисы хранятся в одном Git-репозитории, но для разработки рекомендуется загружать только необходимые компоненты.

## 1. Клонирование репозитория

Для оптимизации загрузки используется **Git Partial Clone + Sparse Checkout**.

```bash
git clone \
    --filter=blob:none \
    --sparse \
    https://github.com/catlilface/rheumatological-disease-portal.git
cd rheumatological-disease-portal
git sparse-checkout set services/bff contracts/http docs
```

После выполнения команд в рабочей директории будут доступны файлы сервиса `services/bff` и файлы из корня репозитория.

`--filter=blob:none` позволяет не загружать содержимое всех файлов заранее, а sparse checkout оставляет BFF, спецификацию для контрактных тестов и документацию.

## 2. Правила работы с Git

### Ветки

Разработка ведётся в отдельных ветках. Название ветки должно соответствовать идентификатору задачи в трекере. Например: `MIS-123`.

### Коммиты

Сообщения коммитов должны:

- Быть написаны на английском языке.
- Кратко и однозначно описывать внесённые изменения.
- Соответствовать формату Conventional Commits (`feat:`, `chores:`, и тд).

## 3. Процесс разработки

Перед началом новой задачи необходимо обновить локальную ветку `main` и создать рабочую ветку.

```bash
# Переключиться на основную ветку
git switch main

# Получить последние изменения
git pull --ff-only origin main

# Создать ветку для задачи
git switch -c MIS-123
```

После внесения изменений:

```bash
# Проверить изменённые файлы
git status

# Добавить необходимые файлы
git add services/bff/path/to/file

# Создать коммит
git commit -m "feat: implement awesome feature"

# Отправить ветку в GitHub
git push -u origin MIS-123
```

## 4. Pull Request и Code Review

После завершения разработки необходимо создать Pull Request в ветку `main` на GitHub.

Порядок действий:

1. Создать Pull Request с описанием изменений.
2. Убедиться, что все обязательные проверки CI успешно пройдены.
3. Добавить тимлида в ревью.
4. При необходимости внести исправления по результатам ревью.

**Тимлид приступает к Code Review только после успешного завершения обязательных проверок CI.**

## 5. Структура backend

BFF — отдельный Go-модуль. Три слоя внутри `internal`: `handler` обрабатывает HTTP, `service` реализует сценарии и доменные правила, `repo` хранит данные и реализует порты сервиса. Пакет `app` собирает их при запуске.

| Каталог в `services/bff/` | Ответственность |
|---|---|
| `internal/models/` | Правила агрегатов: переходы и версии скрининга, снимки результата, кабинет пациента, доступ к отчёту и решения модерации. |
| `internal/service/` | Сценарии по предметным областям, идентификация владельца, идемпотентные команды; контракты репозиториев, часов, генерации ID и проверки паролей. |
| `internal/handler/` | Привязка методов к `operationId` контракта v1, валидация HTTP, cookie, CORS, перевод ошибок и выдача PDF. |
| `internal/handler/middleware/` | Проверка Host, CORS и журнал HTTP-запросов. |
| `cmd/config/` | Значения по умолчанию и настройки из окружения и `.env`. |
| `internal/repo/` | gRPC-клиент IAM, архив кабинетов и результатов (bbolt), хранилище в памяти и встроенные материалы. |
| `pkg/` | Переиспользуемые пакеты для паролей, токенов и отпечатка идемпотентного запроса. |
| `app/` | Сборка зависимостей и жизненный цикл HTTP-сервера. |
| `cmd/server/` | Точка входа процесса BFF. |
| `tests/` | Независимый тестовый клиент: поднимает Go-процесс с TLS и проверяет ответы по контракту. Python не нужен для запуска BFF и не входит в его образ. |

В рабочем BFF изменение кабинета, результат операции и квитанция идемпотентности записываются в одной транзакции bbolt на томе `patient_archive`. Повтор запроса после перезапуска возвращает прежнюю операцию. В контрактных тестах хранилище в памяти использует одну критическую секцию.

## 6. Запуск и проверка BFF

Из корня репозитория:

```bash
cd services/bff
go test -race ./...
go vet ./...
```

Версия Go указана в `go.mod`. Для запуска BFF вместе с IAM и PostgreSQL выполните `make up` из корня репозитория. Порт BFF не публикуется; готовность можно проверить командой `docker compose exec bff wget -qO- http://127.0.0.1:8000/health`.

| Переменная | По умолчанию |
|---|---|
| `BFF_HTTP_ADDR` | `:8000`. Флаг `-addr` имеет приоритет. |
| `BFF_HTTP_READ_HEADER_TIMEOUT`, `BFF_HTTP_READ_TIMEOUT` | `5s`, `15s` |
| `BFF_HTTP_WRITE_TIMEOUT`, `BFF_HTTP_IDLE_TIMEOUT`, `BFF_HTTP_SHUTDOWN_TIMEOUT` | `30s`, `1m`, `10s` |
| `BFF_HTTP_MAX_BODY_BYTES` | `1048576` |
| `MOCK_SESSION_TTL`, `MOCK_REPORT_SHARE_TTL` | `720h`, `24h` (контрактные тесты) |
| `MOCK_MODERATOR_EMAIL`, `MOCK_EXPLANATION_SOURCE` | `moderator@example.test`, `rheumatoid-arthritis` |

После запуска откройте [Scalar API Reference](http://localhost:8080/scalar). Браузер загружает контракт и связанные схемы по путям `/scalar/bff-v1.openapi.yaml` и `/scalar/schemas.yaml` с того же origin, в том числе за HTTPS-прокси. Для загрузки Scalar нужен доступ к `cdn.jsdelivr.net`; отдельный контейнер документации не требуется.

На самом BFF `/docs`, `/redoc` и `/openapi.json` не публикуются. Исходный контракт: [OpenAPI v1](../../contracts/http/bff-v1.openapi.yaml). BFF ищет `contracts/http/` среди родительских каталогов и читает `.env` из корня репозитория; переменные окружения имеют приоритет. Dockerfile копирует контракты в образ.

Для работы браузера с защищёнными cookie используйте TLS на прокси либо `go run ./cmd/server -tls-cert cert.pem -tls-key key.pem`. При терминации TLS на прокси укажите внешний HTTPS origin в `CORS__ALLOW_ORIGINS` и разрешённый Host в `ALLOWED_HOSTS`; заголовки `X-Forwarded-*` не заменяют проверку origin.
Для браузерного клиента настройте существующие CORS-параметры: origin фронтенда,
методы `GET`/`POST`, заголовок `Content-Type` и, если требуется читать имя PDF,
expose-заголовок `Content-Disposition`. По умолчанию cross-origin доступ не разрешён.

## 7. Mock API v1 для фронтенда

Этот раздел описывает изолированный бинарник **контрактных тестов** (`go test -c`), а не режим развернутого BFF. Рабочий процесс обязательно использует [gRPC IAM](../iam/README.md) на `iam:50051` и сертификаты `/run/iam-tls/`; переключателя на локальную идентичность нет. В рабочем режиме доступны регистрация пациента, кабинет и архив скринингов; форум и прочие демонстрационные маршруты не смонтированы. Права и требования к постоянному тому описаны в инструкции IAM. В тестовом бинарнике доступны все операции `/api/v1` без внешних сервисов. У каждого гостя и пациента свои данные в памяти процесса: используйте **одну реплику**; перезапуск сбрасывает все сеансы, результаты и ссылки.

- Без входа: `GET /api/v1/surveys/rheuma_screening_v1`, `GET /api/v1/knowledge-base/articles`, `GET /api/v1/doctor-route` и чтение форума.
- Для скрининга создайте гостя (`POST /api/v1/auth/guest-sessions`); для кабинета зарегистрируйте тестовый email и пароль с версией из `GET /api/v1/auth/medical-data-policy`. Для очереди модерации есть `moderator@example.test`: вход в эту роль **отключён**, пока перед запуском BFF не задан `MOCK_MODERATOR_PASSWORD` в окружении. Регистрацией получить роль нельзя.
- Браузер работает с `HttpOnly; Secure` cookie: используйте HTTPS и `credentials: 'include'`. Для записи нужны доверенный `Origin` и `X-Portal-Request: 1`. Для операций с ответом `202`, а также создания гостя, регистрации и обновления сессии передавайте `Idempotency-Key: <UUID>`. Для повтора создания гостя ранее выданная cookie также обязательна: ключ повтора сам по себе не удостоверяет гостя.
- При открытии кабинета сохраните `session_id` из `GET /api/v1/auth/session` в состоянии формы. Для команд `/me/*` передавайте его в `X-Portal-Session`, в том числе при повторах. Это не токен: BFF проверяет cookie отдельно. Обычная ротация cookie сохраняет `session_id`; при `409 SESSION_CHANGED` отбросьте старый ввод и перечитайте кабинет.
- При разных origin настройте `CORS__ALLOW_ORIGINS` (точный origin фронтенда), `CORS__ALLOW_CREDENTIALS=true`, методы `GET, POST, PUT, DELETE`, заголовки `Content-Type, X-Portal-Request, X-Portal-Session, Idempotency-Key` и expose-заголовки `Location, Retry-After, Content-Disposition` (списки — JSON-массивы).

**Пример цепочки:** возьмите `survey_id`, `weights_version`, `disclaimer_version` из анкеты, передайте их с `disclaimer_accepted: true` в `POST /api/v1/screenings`. Прочитайте `status_url` из `202`; `resources` успешной операции содержит `resource_type: "screening"` и `resource_id` для `GET /api/v1/screenings/{screening_id}`. Версия этого прохождения идёт в `expected_session_version` следующего ответа. ID и версия результата используются и в пояснении, и при заказе PDF.

**Границы мока:** операции завершаются сразу (`succeeded` или `rejected`); дополнительные вопросы Б/Г и веса синтетические, пороги `draft`. PDF статический, пояснение — `curated_fallback`. Для препарата создаются слоты на один демонстрационный день в пределах схемы; при включённых напоминаниях — внутренние уведомления. Реального планировщика и push/email нет. Ссылки на один отчёт действуют 24 часа и могут быть отозваны; BFF отдаёт PDF, а не HTML для получателя.

Проверка цепочек, прав и ответов по JSON Schema: `cd services/bff/tests && uv run --locked pytest -q` из корня репозитория (нужны Go, `uv` и `openssl`). Контрактные тесты не требуют запущенного стенда.

## Kafka inbox и outbox

Пакет `pkg/delivery` принимает команды и события с заголовком Kafka
`mis-delivery`. Ключ партиции формируется из потока и идентификатора сущности.
Команды применяются последовательно по версии. Обработчик получает транзакцию
PostgreSQL и записывает изменения и исходящие события через `delivery.Enqueue`.
Consumer фиксирует offset после commit. При повторной доставке результат
восстанавливается по inbox или `operation_id`.

Неисправимая команда и исчерпанные попытки обработчика попадают в DLQ.
Неисправимое исходящее сообщение остаётся в outbox с отметкой карантина.
Более поздние сообщения с тем же ключом и топиком ждут разбора карантина,
остальные продолжают публиковаться.

### Ручная проверка

1. Из корня полного checkout репозитория запустите `make up-bff-delivery` с Docker Compose 2.24.4
   или новее. Команда создаёт `mis_bff` и запускает демонстрационный BFF,
   IAM, PostgreSQL, Kafka и frontend. Запросы к `/_demo/delivery/` идут через nginx
   на `http://127.0.0.1:8080`. Это единственный опубликованный порт демостенда.
2. Откройте `requests.http` в GoLand или другом JetBrains IDE и выполняйте
   запросы по порядку. При ответе 404 от запроса результата повторите его
   после обработки команды. Запросы используют фиксированные синтетические
   UUID. Для проверки с нуля при сохранённом вольюме задайте новые UUID во всём файле.
3. Для проверки восстановления сначала запустите
   `BFF_DELIVERY_PUBLISH=false make up-bff-delivery` и отправьте первую команду
   с новыми UUID. Проверьте, что запись появилась в outbox с `published_at: null`.
   Запустите `make up-bff-delivery` снова. После публикации у операции
   появится результат, а локальная проекция счётчика обновится.
4. Посмотрите сообщения DLQ после сценариев с ошибками.

   ```sh
   docker compose exec kafka /opt/kafka/bin/kafka-console-consumer.sh \
     --bootstrap-server localhost:19092 --topic dev.bff.delivery.v1.dead \
     --from-beginning --timeout-ms 3000
   ```

   Остановите демонстрационный стенд командой
   `docker compose -f compose.yaml -f infra/bff-delivery.compose.yaml down`.

Демонстрационные маршруты работают при `BFF_DELIVERY_ENABLED=true`. Обычный
`make up` подключает BFF к Kafka для команд Content и сохраняет изоляцию от PostgreSQL. Существующие маршруты
`/api/v1` используют IAM и архив пациента независимо от режима доставки.
Для интеграционных тестов с отдельными контейнерами запустите
`make test-bff-delivery`.

## Content: публикации и редакционный API (MIS-34)

`internal/repo/content.Sender` отправляет Protobuf-команды с оболочкой MIS-29. Ключ повтора связывается с субъектом и fingerprint запроса; постоянный `ContentIntent` хранит исходные ID, payload и Kafka header в архиве BFF до попытки отправки. Access/refresh-токены в этот журнал и Kafka не передаются. Квитанция возвращается после подтверждения брокера; тайм-аут допускает повтор только той же команды, а не создание новой операции.

После смены `BFF_CONTENT_COMMAND_TOPIC` повтор сохранённого intent отправляется в текущий настроенный топик. Исходные ID, ключ записи, payload, Kafka header и контекст сессии сохраняются; миграция журнала не требуется.

Отправитель принимает actor/session из актуального IAM-контекста BFF и отклоняет команды с переданной извне metadata. editor создаёт/изменяет/передаёт на проверку; admin одобряет/публикует/снимает/удаляет. Content независимо перепроверяет живую сессию и роль при выполнении команды. HTTP возвращает 202 после Kafka ack; фактический исход читается из Content по `/api/v1/operations/content/{operation_id}` только инициатором с редакционной ролью.

Настройки команд: `BFF_CONTENT_COMMANDS_ENABLED`, `BFF_CONTENT_BROKERS`, `BFF_CONTENT_COMMAND_TOPIC`. Compose/deploy и Kubernetes включают запись по умолчанию; самостоятельный BFF требует явного включения. `CONTENT_GRPC_ADDRESS` (по умолчанию `content:50051`) задаёт адрес чтения, с BFF mTLS-сертификатом из `/run/iam-tls`. Публичные production-маршруты всегда обращаются к Content, независимо от флага записи; при недоступности возвращают 503. Fixtures остаются только в тестовом demo и существующем синтетическом пояснении скрининга.

Минимальный редакционный API: POST `/api/v1/content/materials` с `{content: ...}`; GET/PUT/DELETE `/api/v1/content/materials/{material_id}`; GET `/versions/{version}`; POST `/submissions`, `/approvals`, `/publications`, `/unpublications`. Для PUT передаются content и expected_version, для перехода/удаления — expected_version. Командам нужны cookie, Idempotency-Key и браузерные заголовки. Поля автора, рецензента, статуса и metadata запрещены схемой. Все чтения/история проверяются Content через IAM и не кешируются. Полные схемы — в OpenAPI.

Основной стенд даёт BFF доступ к брокеру, сохраняя изоляцию от PostgreSQL/SeaweedFS/Qdrant; overlay `infra/content-delivery.compose.yaml` оставлен для совместимости. Подготовка создаёт trust bundle `portal-tls-v3` с отдельным сертификатом Content и сохраняет прежние сертификаты IAM/BFF/Screening. Первоначальная публикация и проверка восстановления описаны в [Content README](../content/README.md).

Межъязыковые проверки и регрессия MIS-29 на одноразовом стенде:

```powershell
& packages/service-runtime/.venv/Scripts/python.exe services/content/tests/run_delivery.py
```
