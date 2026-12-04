.PHONY: up deploy down migrate test-db prepare test-kind test-infra

COMPOSE := docker compose

up: migrate
	docker compose up --build -d --wait

deploy: COMPOSE := docker compose -f deploy.yml
deploy: migrate
	$(COMPOSE) up -d --wait

prepare:
	@sh infra/db/prepare.sh

migrate: prepare
	$(COMPOSE) up -d --wait postgres
	$(COMPOSE) run --rm --no-deps db-bootstrap
	sh infra/db/migrate.sh --docker "$$($(COMPOSE) ps -q postgres)"

down:
	docker compose down

.PHONY: test-deploy
test-deploy:
	bash infra/tests/deploy.sh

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
