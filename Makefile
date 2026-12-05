.PHONY: up deploy deploy-with-armor down migrate test-db prepare test-kind test-infra

COMPOSE := docker compose

up: migrate
	docker compose up --build -d --wait

deploy: COMPOSE := docker compose -f deploy.yml
deploy: migrate
	$(COMPOSE) up -d --no-build --wait

deploy-with-armor:
	@docker info --format '{{range .SecurityOptions}}{{println .}}{{end}}' | grep -qx 'name=apparmor' || { echo 'Docker with AppArmor is required on the local Linux host' >&2; exit 1; }
	@priv=; if [ "$$(id -u)" != 0 ]; then priv=sudo; fi; \
	  $$priv install -o root -g root -m 0644 infra/apparmor/mis-selfhost /etc/apparmor.d/mis-selfhost && \
	  $$priv apparmor_parser -r -T /etc/apparmor.d/mis-selfhost
	$(MAKE) deploy COMPOSE='docker compose -f deploy.yml -f deploy.apparmor.yaml' MIS_DEPLOY_WITH_ARMOR=1

prepare:
	@sh infra/db/prepare.sh

migrate: prepare
	$(COMPOSE) up -d --wait postgres
	$(COMPOSE) run --rm --no-deps db-bootstrap
	sh infra/db/migrate.sh --docker "$$($(COMPOSE) ps -q postgres)"

down:
	docker compose down

.PHONY: test-deploy test-cd
test-deploy:
	bash infra/tests/deploy.sh

test-cd:
	bash infra/cd/test-restart.sh
	python3 infra/cd/test-delivery.py

test-db:
	bash infra/db/test.sh

test-infra:
	bash infra/tests/smoke-guards.sh
	bash infra/tests/secret-guards.sh
	bash infra/tests/compose-ports.sh
	python3 -m unittest infra.tests.test_k8s_rollout

test-kind:
	bash infra/kind/check.sh

BFF_DELIVERY_COMPOSE := docker compose -f compose.yaml -f infra/bff-delivery.compose.yaml

.PHONY: up-bff-delivery test-bff-delivery

up-bff-delivery:
	@sh infra/db/prepare.sh
	$(BFF_DELIVERY_COMPOSE) up -d --wait postgres kafka
	$(BFF_DELIVERY_COMPOSE) run --rm --no-deps db-bootstrap
	sh infra/db/migrate.sh --docker "$$($(BFF_DELIVERY_COMPOSE) ps -q postgres)"
	$(BFF_DELIVERY_COMPOSE) up --build -d --wait iam bff frontend

test-bff-delivery:
	bash infra/db/test-bff-delivery.sh

TEST_PYTHON := uv run --locked --project packages/service-runtime
CONTENT_TEST_PYTHON ?= $(TEST_PYTHON) --group test python
.PHONY: test-content test-content-delivery
test-content:
	$(CONTENT_TEST_PYTHON) services/content/tests/run_postgres.py

test-content-delivery:
	$(CONTENT_TEST_PYTHON) services/content/tests/run_delivery.py

AI_TEST_PYTHON ?= $(TEST_PYTHON) --group ai --group test python
.PHONY: test-ai test-ai-unit test-ai-container
test-ai:
	$(AI_TEST_PYTHON) services/ai/tests/run.py --postgres --coverage

test-ai-unit:
	$(AI_TEST_PYTHON) services/ai/tests/run.py

test-ai-container:
	$(AI_TEST_PYTHON) services/ai/tests/run_container.py
