# AI: пояснение анкеты и диалог

Сервис принимает снимок анкеты и уже рассчитанного результата, объясняет сведения
и термины и поддерживает продолжение диалога. Диагнозы, рекомендации, лекарства,
дозировки и изменение лечения запрещены системным промптом. Отдельный проверяющий
вызов модели допускает только `ALLOW`/`BLOCK`; ошибка проверки закрывает выдачу,
`BLOCK` заменяет ответ фиксированным отказом. Проверка моделью не гарантирует
отсутствие всех возможных ошибок LLM.

Процесс реализован через LangGraph:
`prepare_context → generate → validate_output`.
Состояние выполнения типизировано, а завершённые сообщения и версии снимков
хранятся транзакционно в PostgreSQL `mis_ai`. Checkpointer LangGraph не используется:
после перезапуска восстанавливается диалог, незавершённый запрос клиент повторяет.
Сервис не читает чужие БД. Content, RAG и автоматическая доставка контекста из Kafka
в этот этап не входят. Публичные маршруты BFF и UI для диалога пока не подключены.

## Запуск

В корневом `.env` задайте:

```dotenv
AI_ENABLED=true
AI_API_HOSTNAME=https://openrouter.ai/api/v1
AI_MODEL=<идентификатор выбранной модели>
AI_API_KEY=<ключ провайдера>
```

Можно указать любой OpenAI-compatible Chat Completions API: полный базовый URL
включает нужный провайдеру префикс (`/v1`, `/api/v1` и т. п.). Модель должна
поддерживать Chat Completions, streaming и system messages. Для локального
провайдера допустим HTTP и непустой ключ-заглушка. В Docker `localhost` указывает
на сам контейнер: провайдер на хосте Docker Desktop доступен через
`http://host.docker.internal:<порт>/v1`. `.env` подставляется Docker Compose;
сам Python-процесс читает переменные окружения, файл `.env` самостоятельно не загружает.

Запуск стенда — `make up`. При обновлении работающего стенда выполните `make prepare`
и `make migrate`, затем пересоздайте IAM/BFF/AI с новыми настройками образов и TLS.
IAM, BFF и AI используют `portal-tls-v6`. Подготовка сохраняет существующие ключи, в том числе AI из прежнего `portal-tls-v4`, и не перезаписывает старые комплекты.
При `AI_ENABLED=false` процесс и health работают, генерация отвечает
`FAILED_PRECONDITION / AI_DISABLED`, внешних вызовов модели нет.

| Переменная | По умолчанию | Допустимо |
| --- | --- | --- |
| `AI_ENABLED` | `false` | `true` или `false` |
| `AI_API_HOSTNAME` | пусто | HTTP(S) base URL без credentials/query/fragment |
| `AI_MODEL` | пусто | Идентификатор модели |
| `AI_API_KEY` | пусто | Непустой ключ при включённом AI |
| `AI_REQUEST_TIMEOUT_SECONDS` | `45` | 0.1–300 секунд на обработку RPC |
| `AI_MAX_OUTPUT_TOKENS` | `1024` | 1–8192; также локальный предел ответа 16 × это значение символов |
| `AI_MAX_HISTORY_PAIRS` | `10` | 1–100 последних полных пар |
| `AI_MAX_CONTEXT_CHARS` | `24000` | 2048–200000 символов, включая системный промпт |
| `AI_IAM_ADDRESS` | `iam:50051` | Адрес mTLS IAM, для прямого запуска процесса |

При включённом AI обязательны hostname, model и api_key. Некорректная конфигурация
останавливает запуск без вывода секретов. Автоповторы SDK отключены. История
сокращается полными парами; слишком большой обязательный контекст отклоняется.
Лимит символов не является точным подсчётом токенов произвольной модели.

## gRPC и память

Контракт — [ai.proto](../../contracts/grpc/v1/ai.proto). Доступ только из внутренней
сети по mTLS, прикладные RPC разрешены только сертификату BFF. Bearer credential
передаётся через `authorization: Bearer ...`. Actor проверяется в IAM. У AI нет
опубликованных портов; в Kubernetes используется только ClusterIP и ingress от BFF.
Отдельная Compose-сеть `ai_egress` обеспечивает исходящие запросы провайдеру.

- `Chat` возвращает полный проверенный ответ.
- `StreamChat` сразу выдаёт `preparing`, `generating`, `validating`, затем проверенный
  текст частями до 256 символов и `completed`. Нумерация начинается с 1. Текст
  буферизуется до окончания проверки; это не передача сырых токенов провайдера.
- `GetConversation` возвращает актуальный снимок и ограниченную последними парами
  историю. Все сообщения остаются в БД; доступ проверяется для каждой версии
  результата, встречающейся в возвращаемой истории.

Идентификаторы — канонические UUIDv7 в нижнем регистре. Для нового диалога нужны
новый `conversation_id`, `expected_revision=0` и `snapshot`. BFF обязан получить
снимок и владельца у доверенного источника, не копировать owner из браузера.
Снимок ограничен анкетой и готовым результатом. Их текст трактуется как данные.
Персональные идентификаторы не входят в prompt; содержимое анкеты всё же передаётся
выбранному внешнему провайдеру при включении генерации.

Продолжение использует тот же `conversation_id`, новую `context.request_id`,
полученную `revision` как `expected_revision` и новый вопрос. `snapshot` можно
опустить. Новая версия снимка полностью заменяет прежнюю; старые сообщения не
попадают в prompt новой версии. Владелец и `result_id` неизменны. Повтор той же
версии с другим содержимым, устаревшая версия и конфликт ревизии дают `ABORTED`.

Повтор успешного запроса с прежним `request_id` и идентичным protobuf-содержимым
возвращает сохранённый ответ без новой генерации. Токен metadata не входит в
fingerprint; actor/session запроса входит. Повтор с изменённым содержимым —
`ABORTED / REQUEST_ID_CONFLICT`. Даже повтор требует свежего IAM. Смена сессии
означает новый запрос с новым request_id.

PostgreSQL advisory lock сериализует изменения одного диалога между процессами.
Сохраняются только завершённые пары. При ошибке модели, проверки, IAM или отмене
до commit транзакция откатывается. Если соединение прервалось после commit,
повтор с тем же request_id получает сохранённый ответ. Уже переданные фрагменты
при отзыве доступа не отзываются; следующие фрагменты не выдаются.

IAM проверяет `requestExplanation` до передачи контекста модели и `getExplanation`
до сохранения/выдачи ответа и перед каждым текстовым фрагментом. Отказ и недоступность
IAM закрывают выдачу. Токены, API key, анкеты, история и ответы не логируются;
LangSmith tracing принудительно выключен в графе, debug-логирование SDK отключено.
HTTP-запросы прерываются по абсолютному deadline и отмене клиента, включая heartbeat-потоки.
История ограничена также 3 MiB сериализованного ответа; перед возвратом проверяется
срок действия всех разрешений IAM.

## Пример доверенного клиента

Python-stubs генерируются при сборке образа. Следующий код выполняется во
внутренней сети с отдельным BFF-сертификатом и уже полученным токеном/actor.
Идентификаторы результата, владельца и снимок должен разрешить вызывающий BFF.

```python
from pathlib import Path
from uuid import uuid7
import grpc
from contracts.grpc.v1 import ai_pb2 as ai, ai_pb2_grpc as rpc

root = Path('/run/client-tls')  # BFF leaf, не ключ AI
credentials = grpc.ssl_channel_credentials(
    (root/'ca.crt').read_bytes(), (root/'tls.key').read_bytes(),
    (root/'tls.crt').read_bytes())
req = ai.ChatRequest(conversation_id=str(uuid7()), expected_revision=0,
                     message='Что означает этот термин в анкете?')
req.context.request_id = str(uuid7())
req.context.actor.CopyFrom(principal.actor)  # Результат IAM Authenticate
req.snapshot.result_id = trusted_result_id
req.snapshot.version = trusted_result_version
req.snapshot.owner_subject_id = trusted_owner_id
req.snapshot.questionnaire.update(trusted_answers)
req.snapshot.result.update(trusted_result)

with grpc.secure_channel('ai:50051', credentials) as channel:
    client = rpc.AiServiceStub(channel)
    for event in client.StreamChat(
        req, metadata=[('authorization', 'Bearer '+access_token)], timeout=60
    ):
        if event.WhichOneof('payload') == 'delta':
            print(event.delta, end='', flush=True)
        elif event.WhichOneof('payload') == 'completed':
            revision = event.completed.revision
```

В Kubernetes настройки читаются из необязательного ConfigMap `ai-settings` с
ключами `AI_ENABLED`, `AI_API_HOSTNAME`, `AI_MODEL` и лимитами из таблицы; API key —
из Secret `ai-provider`, ключ `api-key`. Без них генерация выключена. TLS Secret —
`portal-tls-v6-ai`. Эти настройки не требуют публичного Service/Ingress.

## Проверки

```sh
make test-ai             # Все тесты + реальный временный PostgreSQL + branch coverage 100%
make test-ai-unit        # Без PostgreSQL; DB-зависимые тесты явно skipped
make test-ai-container   # Сборка и настоящий IAM → AI → синтетический HTTP/SSE provider
```

Нужны Docker и OpenSSL 3. По умолчанию Make запускает Python через `uv run --locked` с группами `ai` и `test`. Контейнерные проверки создают собственные БД, временные
сети, сертификаты и случайные тестовые пароли, затем удаляют только свои ресурсы.
Рабочий стенд и `.secrets` не используются. Реальные анкеты и внешние LLM-ключи
для тестов не нужны. Для Windows можно задать `AI_TEST_PYTHON` на путь Python
в virtualenv. Coverage исключает тестовый код и входной `__main__` guard;
сгенерированные stubs находятся вне исходников сервиса.
