# Стенд MVP: Compose и тестовый Kubernetes

Для разработки на **синтетических данных**. Один экземпляр каждого компонента; это не production и не резервная копия. В Compose на хост публикуется только порт `frontend` (`PORTAL_HTTP_PORT`, по умолчанию 8080); nginx передаёт запросы к API во внутренний BFF. Для сессий и проверки доступа BFF вызывает [IAM по mTLS](../services/iam/README.md). Библиотеку и маршрут к врачу читает из Content по gRPC, изменения направляет командами Kafka; Screening, Cabinet и сообщество используют тот же принцип. Reporting пишет PDF в закрытый SeaweedFS, Documents управляет выдачей. [Порядок проверки сценариев](../docs/clean-install.md).

| Компонент | Внутренний адрес | Что сохраняется |
|---|---|---|
| PostgreSQL 18.7 | `postgres:5432` | В Compose и Kubernetes один сервер и восемь отдельных баз: `mis_iam`, `mis_content`, `mis_screening`, `mis_cabinet`, `mis_reporting`, `mis_files`, `mis_ai`, `mis_bff` |
| Apache Kafka 4.4.0 (KRaft) | `kafka:19092` | Журналы, метаданные и смещения |
| SeaweedFS 4.54 | `seaweedfs:8888` | Содержимое и индекс filer на одном томе `/data`; клиент — Files |
| Qdrant 1.20.2 | `qdrant:6333` | Коллекции и векторы; будущий клиент — AI |
| IAM | `iam:50051` (mTLS) | Субъекты, сессии, дайджесты токенов и аудит доступа в `mis_iam` |
| Content (Python 3.15) | `content:50051` | Версии, источники, рецензирование и публикации в `mis_content`; Kafka consumer/outbox, gRPC по mTLS |
| [Reporting](../services/reporting/README.md) / Documents | `reporting:50051` (health), `documents:50051` (mTLS) | Kafka → `mis_reporting` → private SeaweedFS → signed metadata → `mis_files` |
| Python-каркасы | `{screening,files}:50051` | gRPC-серверы по [`contracts/grpc/v1`](../contracts/grpc/v1), без бизнес-данных |


## Локальный запуск

Из корня полного checkout, с Make, OpenSSL 3, запущенным Docker и Compose v2.24+ (или v5). Для первой сборки и загрузки образов нужен интернет. Устанавливать PostgreSQL или dbmate на хост не нужно.

```sh
make up              # секреты → PostgreSQL → роли и БД → dbmate → backend-стенд
docker compose ps
curl -fsS http://127.0.0.1:8080/api/v1/auth/medical-data-policy
docker compose exec -T bff wget -qO- http://127.0.0.1:8000/health
```

`make migrate` поднимает только PostgreSQL и применяет недостающие миграции. `make down` останавливает стенд **без удаления** именованных томов. При следующем `make up` используйте то же имя Compose-проекта и те же файлы `.secrets/`. Старые БД без префикса не переименовываются, их данные не переносятся. Для чистой проверки не удаляйте рабочий том: `make test-db` создаёт отдельный временный проект и удаляет только его том.

Первоначальная библиотека: `python3 infra/content_setup.py --create-accounts --base-url http://localhost:8080`. Если администратор IAM уже создан, добавьте `--admin-email <его email>`: пароль вводится скрыто, для автоматизации доступен `CONTENT_IMPORT_ADMIN_PASSWORD`. Команда использует существующего администратора или однократный bootstrap нового IAM, создаёт редактора и публикует четыре статьи MIS-25 и маршрут через HTTP/Kafka. Пароли — только в `.secrets/content-operators.json`; журнал импорта — `.secrets/content-import.sqlite3`. Повтор запускайте без `--create-accounts`: он проверяет текущие публикации, не создавая новые версии. Подробнее — [Content README](../services/content/README.md). При другом `PORTAL_HTTP_PORT` измените `--base-url`; на Windows используйте Python 3.15 из `packages/service-runtime/.venv/Scripts/python.exe`. Родительские переменные окружения имеют приоритет над `.env`; `DEBUG` должен быть булевым.

`make prepare` не заменяет действующие TLS-ключи. `portal-tls-v4` исторически использовался двумя ветками для разных сервисов: AI либо Cabinet/Reporting. Подготовка проверяет старый комплект и сохраняет его неизменным. Content использует `portal-tls-v3`, Cabinet/Reporting — `portal-tls-cabinet-v4`, Screening/Documents — `portal-tls-v5`, IAM/BFF/AI — `portal-tls-v6` с доверием ко всем нужным клиентам. Существующие сертификаты переиспользуются; если в старом v2 не было Documents или на стенде ещё не было AI, выпускается только недостающая идентичность соответствующего этапа. Частичный или противоречивый комплект — ошибка, а не повод для ротации. На macOS при необходимости используется Homebrew `openssl@3`. Закрытый ключ Ed25519 для подписи метаданных получает только Reporting; Documents проверяет подпись открытым ключом.

Команды Content подписываются отдельным HMAC-ключом `${MIS_SECRET_DIR:-.secrets}/content-command-key`, который создаёт `make prepare`. Только BFF и Content получают read-only файл `/run/command-auth/key`; в Kubernetes его хранит Secret `content-command-auth`. Ключ не передаётся screening/reporting и не заменяет ключ IAM. Существующий ключ сохраняется при повторной подготовке; повреждённый или удалённый после инициализации ключ не генерируется заново. При обновлении сначала остановите редакционные записи и дождитесь обработки старой очереди: новый Content отклоняет неподписанные сообщения. [Подробности проверки и обновления](../services/content/README.md#kafka-и-восстановление-шаг-3).

### Подключение и миграции

Пример: Screening подключается к `postgres:5432/mis_screening` как `mis_screening_app`; пароль доступен внутри этого контейнера в `/run/secrets/db-password`. Проверить реальное подключение: `docker compose exec screening python database.py screening`. Остальные владельцы используют тот же шаблон имени. BFF подключён только со своей ролью `mis_bff_app`; порт 5432 не опубликован. В `.env` копируются настройки из `.env.example`, но пароли БД туда не записываются. Храните сгенерированные секреты отдельно от Git; замена файла не меняет пароль уже существующей роли.

`db-bootstrap` создаёт роли и базы с отдельными владельцами. `make migrate` запускает одноразовый контейнер dbmate. Dbmate подключается к каждой базе под `mis_<сервис>_migrator` и запускает [`dbmate migrate`](https://github.com/amacneil/dbmate) в строгом порядке; административный пароль ему не нужен. Прикладная роль не владеет БД и не может ни выполнять DDL, ни менять историю `migration.schema_migrations`. Прикладные таблицы находятся в `public`. Файлы dbmate `-- migrate:up` / `-- migrate:down` лежат в `services/<сервис>/migrations/`; общий технический слой UUIDv7 и inbox/outbox — в `infra/db/common/`. Номера в этих двух каталогах для каждой БД не должны пересекаться. Новая миграция задаёт `SET LOCAL search_path = public;` в обеих секциях, чтобы DDL не попал в схему журнала. **Применённый SQL не редактируют:** dbmate хранит версии, не контрольные суммы. Для исправления добавляют следующий файл. `dbmate drop` и откат миграций не входят в обычный запуск.

## Тестовый Kubernetes с нуля

Воспроизводимая проверка: **Docker 29.8.2, kind 0.33.0, Kubernetes 1.37.0, macOS arm64**.
[Результаты и границы проверки](../docs/clean-install.md#что-проверено-на-этой-ветке).
Нужны Docker 28+ (`docker save --platform`), Compose, `kind`, `kubectl`, Python 3.15, OpenSSL и Make;
для загрузки образов нужен интернет. Желательно выделить Docker минимум 8 GiB RAM.

```sh
make test-infra             # проверки отказов smoke и работы с Secret, без Docker
make test-kind              # новый одноузловой кластер, все проверки, удаление кластера
KEEP_KIND=1 make test-kind  # оставить кластер для диагностики
```

`infra/kind/check.sh` создаёт уникальный кластер `rdp-check-<PID>`, отдельный kubeconfig и секреты
в `.secrets/kind-check.*/`. Текущий пользовательский kube-context и работающий Compose не меняются.
Скрипт собирает 7 прикладных образов (`SKIP_BUILD=1` использует готовые), импортирует только платформу узла, запускает bootstrap/dbmate,
проверяет собственные и 30 запрещённых SQL-подключений, доменные SQL-инварианты, HTTP через
port-forward, gRPC, Kafka, сетевую изоляцию и сохранность всех четырёх PVC после пересоздания Pod.
Повторный `up.sh` не должен менять журнал применённых миграций. По умолчанию собственный кластер
удаляется и при успехе, и при ошибке; диагностика остаётся в приватном каталоге. Для оставленного
кластера путь к kubeconfig выводится в конце; `MIS_SECRET_DIR=<тот каталог>/credentials` обязателен
при повторном запуске `up.sh`. Не путайте эти секреты с секретами работающего Compose.

После миграций `infra/k8s/up.sh` один раз рендерит Kustomize и применяет ресурсы по этапам:
инфраструктура → IAM → потребители команд, включая Cabinet → BFF. Каждый этап ждёт готовности
своих workloads и удаления завершающихся Pod. Это закрывает окно, в котором новый BFF мог бы
отправить команду старому потребителю или обратиться к старому IAM. Ошибка или таймаут
завершает обновление до применения следующих этапов; BFF не обновляется при сбое потребителя.

Каждый вызов обновляет аннотацию шаблона Pod приложений, чтобы одинаковый локальный тег `:mvp`
не оставлял предыдущий процесс работающим. Новые образы должны быть заранее загружены в узлы;
`infra/kind/check.sh` делает это перед вызовом установщика. PostgreSQL и остальные инфраструктурные
workloads не получают принудительного перезапуска от этой аннотации. `make test-infra` проверяет
порядок этапов, отказы зависимостей и ожидание старых Pod без подключения к кластеру.

[`kind/config.yaml`](kind/config.yaml) даёт kubeadm до пяти минут на API control plane при первом запуске образов; ожидание готовности узла после инициализации остаётся отдельным. Настройка использует [официальные kubeadm config patches kind](https://kind.sigs.k8s.io/docs/user/configuration/#kubeadm-config-patches) и [timeouts kubeadm v1beta4](https://kubernetes.io/docs/reference/config-api/kubeadm-config.v1beta4/).

### NetworkPolicy и БД

kind использует [kindnet](https://kind.sigs.k8s.io/docs/user/configuration/#disable-default-cni).
Для фактической изоляции стенд устанавливает **kube-router 2.12.0 только как NetworkPolicy firewall**,
не заменяя kindnet/kube-proxy. Конфигурация основана на [официальном firewall-only манифесте](https://github.com/cloudnativelabs/kube-router/blob/v2.12.0/daemonset/kube-router-firewall-daemonset.yaml).
DaemonSet требует privileged/hostNetwork в системном namespace: устанавливайте его только в
свой тестовый kind, не в существующий кластер с другим policy controller. В K3s уже есть свой
контроллер NetworkPolicy. Одни YAML-политики без enforcement не доказывают запрет подключения.

Kubernetes теперь использует **те же** `infra/db/bootstrap.sh`, `migrate.sh` и миграции владельцев,
что Compose: восемь `mis_*` БД, разные app/migrator роли и Secret каждого приложения.
BFF не получает SQL-паролей; административный пароль доступен только PostgreSQL/bootstrap,
dbmate получает только migrator-пароли. AI предоставляет внутренний mTLS gRPC API с памятью и streaming; генерация по умолчанию выключена. [Настройка AI](../services/ai/README.md).
`infra/k8s/init.sql` не монтируется: теперь он воспроизводит старые БД только в тесте обновления.

Bootstrap и миграции — последовательные Jobs. После readiness PostgreSQL Job дополнительно
ждёт доступности по сети (включая схождение NetworkPolicy); отказ Job обнаруживается без ожидания
всего таймаута. Только после успешных миграций применяются прикладные Deployment.
Существующие Secret не перезаписываются другими паролями. Сохраните исходные файлы: новая
генерация секрета не меняет пароль существующей PostgreSQL-роли. Параллельный запуск
блокирует ConfigMap `db-deploy-lock`. Если процесс был принудительно завершён и блокировка
осталась, убедитесь, что другой `up.sh` не работает и Jobs не выполняются, прежде чем удалить
**только блокировку** (`kubectl -n rdp-mvp delete configmap db-deploy-lock`).

**При первом обновлении старого стенда** сохраните резервную копию нужных данных. Если раньше
использовался только Secret `postgres-password`, скопируйте исходный файл `postgres-password`
в отдельный приватный `MIS_SECRET_DIR`; `up.sh` подготовит новые пароли ролей. На уже обновлённом
стенде используйте полный исходный каталог. Bootstrap оставит старые БД и их содержимое на PVC,
но отзовёт у `PUBLIC` права `CONNECT` и `TEMP` для шести старых имён. Это относится и к Compose.
Если в этих БД были не только тестовые данные, их перенос в `mis_*` — отдельная операция.

Для **уже подготовленного локального** kind/k3d с импортированными образами, рабочими RWO PVC
и NetworkPolicy controller:

```sh
export KUBECONFIG=/путь/к/отдельному/kubeconfig
export MIS_SECRET_DIR=/путь/к/исходным/credentials
bash infra/k8s/up.sh
bash infra/k8s/check-db.sh
kubectl -n rdp-mvp port-forward --address=127.0.0.1 svc/bff 8001:8000
# В другом терминале: python3 infra/k8s/check-http.py http://127.0.0.1:8001
```

`up.sh` требует явный kubeconfig, отказывается от контекстов вне `kind-*`/`k3d-*` и не удаляет PVC.
После новых миграций снова запускайте `up.sh`, а не только `kubectl apply -k`.
При пересборке того же тега импортируйте новый образ и перезапустите нужный Deployment.
`port-forward` — административный доступ через kubeconfig, не публичный маршрут.
Удаление namespace, PVC или kind-кластера может уничтожить его данные. Административные права
`exec`, `port-forward`, создания и разметки Pod нельзя выдавать конечным пользователям.
Стенд без TLS/SASL на Kafka, HA и внешнего HTTPS ingress — не production и не резервная копия;
все данные проверок синтетические. Фронтенд в этот backend-стенд не входит.

## Ответы сервисов и логи

IAM, Screening, Content и AI используют `services/<имя>/main.py`. Cabinet — отдельный Go-процесс из образа BFF; Documents и Reporting собираются из разных `cmd` одного Go-модуля. В `packages/service-runtime` общие сборка, транспорт и техническая проверка подключения к БД. Для изменения ответа правьте файл владельца. Обращения к бизнес-RPC, HTTP и Kafka логируются через Loguru: `*.received` и `*.response` (у Kafka — `kafka.result`) связаны полем `call`. В логах видны тип запроса, тип ответа или код отказа; содержимое анкет, тела сообщений, токены и байты файлов не записываются. Смотреть: `docker compose logs -f screening` или `kubectl -n rdp-mvp logs -f deploy/screening`.

## Приёмочные проверки

`make test-db` можно выполнить даже при остановленном стенде. Проверка сопоставляет прикладные таблицы с владельцами, использует восемь настоящих логинов по TCP, проверяет запрет DDL и все 56 чужих подключений. Доменным тестам передаются только синтетические данные. После пересоздания контейнера на том же томе проверяются строки, UUID и неизменность истории миграций. Следующие скрипты проверяют уже запущенный стенд:

| Когда запускать | Что проверяет скрипт |
| --- | --- |
| После изменения gRPC-ответов, обработки команд или сетевых правил | [`check-transport.sh`](check-transport.sh) проверяет настоящий mTLS Content и ответы остальных сервисов, отправляет испорченную недоверенную запись и сопоставляет безопасный DLQ с координатами Kafka. Проверяет доступ BFF к Kafka и своему PostgreSQL, а также изоляцию от SeaweedFS и Qdrant. Сервисы не перезапускает. |
| После изменения публикаций Content или восстановления доставки | `python3 infra/content_smoke.py --base-url http://localhost:8080` проверяет lifecycle статьи/маршрута, права, черновики, события из Kafka против outbox и тестовую AI-проекцию; перезапускает Content/PostgreSQL/Kafka/BFF, сохраняя тома и согласованный корпус. Требует первоначального импорта. |
| После изменения томов или конфигурации хранилищ | [`smoke.sh`](smoke.sh) проверяет наличие восьми прикладных БД, записывает и читает SQL-строку, Kafka-сообщение, файл в SeaweedFS и точку в Qdrant. Затем пересоздаёт контейнеры или Pod этих четырёх компонентов и повторяет чтение. При успехе удаляет созданные тестовые объекты, сохраняя тома. |

**`smoke.sh` временно прерывает доступ к брокеру и хранилищам.** Используйте его только на тестовом стенде; перед запуском проверьте имя Compose-проекта или текущий контекст Kubernetes. При ошибке тестовые объекты могут остаться для диагностики.

### Docker Compose

```sh
# Используйте то же имя Compose-проекта, что и при make up.
bash infra/check-transport.sh compose
bash infra/smoke.sh compose
```

### Kubernetes

```sh
export KUBECONFIG="$PWD/.secrets/kubeconfig"
kubectl config current-context  # отдельный kind-*/k3d-*; namespace rdp-mvp
bash infra/k8s/check-db.sh
bash infra/check-transport.sh k8s
bash infra/smoke.sh k8s
```

Проверки независимы: можно выполнить только нужную команду. При успехе каждый скрипт выводит `OK: …`; при ошибке завершается с ненулевым кодом.

Проверка транспорта использует `dev.content.commands.v1` и безопасный DLQ: приём команды не подтверждает выполнение бизнес-операции. Content smoke отдельно ждёт исход владельца и сверяет зафиксированные события. При ошибке смотрите `docker compose logs <имя>` или `kubectl -n rdp-mvp describe pod <имя>` и `kubectl -n rdp-mvp logs <имя>`.
