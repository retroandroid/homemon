UV ?= uv
export UV_CACHE_DIR ?= /tmp/homemon-uv
export ANSIBLE_HOME ?= /tmp/homemon-ansible
export ANSIBLE_LOCAL_TEMP ?= /tmp/homemon-ansible/tmp
.PHONY: setup dev demo lint typecheck test integration-test build up down migrate enroll-device dashboard backup restore deploy-staging smoke-test infra-check vertical-smoke
setup:
	$(UV) sync --locked
dev:
	$(UV) run --locked uvicorn homemon.api.app:app --host 127.0.0.1 --reload --log-config logging.json --no-access-log
demo:
	$(UV) run --locked homemon demo
lint:
	$(UV) run --locked ruff check src tests scripts migrations
	$(UV) run --locked ruff format --check src tests scripts migrations
typecheck:
	$(UV) run --locked mypy src
test:
	$(UV) run --locked pytest -q -m 'not integration'
integration-test:
	@test -n "$$HOMEMON_INTEGRATION_DATABASE_URL" || { echo "Missing integration database URL"; exit 1; }
	$(UV) run --locked pytest -q -m integration
build:
	$(UV) build --no-sources
	docker compose build
up:
	docker compose up -d --build --wait
down:
	docker compose down
migrate:
	$(UV) run --locked alembic upgrade head
enroll-device:
	$(UV) run --locked homemon enroll-device --name '$(NAME)'
dashboard:
	$(UV) run --locked $(if $(wildcard .env),--env-file .env) homemon dashboard
backup:
	HOMEMON_DIR="$(CURDIR)" $(UV) run --locked $(if $(wildcard .env),--env-file .env) bash scripts/backup.sh
restore:
	bash scripts/restore.sh '$(FILE)' '$(TARGET)'
deploy-staging:
	cd infra/ansible && $(UV) run --project ../.. --locked ansible-playbook -i inventory.yml site.yml -e @environments/staging.yml -e @vault.yml --ask-vault-pass -e homemon_image='$(IMAGE)'
smoke-test:
	$(UV) run --locked homemon smoke-test
infra-check:
	$(UV) run --locked yamllint .github infra compose.yaml compose.dev.yaml .yamllint.yml
	cd infra/ansible && $(UV) run --project ../.. --locked ansible-playbook -i inventory.example.yml site.yml --syntax-check
	$(UV) run --locked ansible-lint infra/ansible/site.yml
	for script in scripts/*.sh; do bash -n "$$script"; done
	docker compose --env-file .env.example config --quiet
vertical-smoke:
	$(UV) run --locked python scripts/vertical_smoke.py

.PHONY: web
web:
	$(UV) run --locked $(if $(wildcard .env),--env-file .env) homemon web

.PHONY: server
server: setup
	test -f .env || (umask 077 && cp .env.example .env)
	$(UV) run --locked python scripts/init_env.py
	$(MAKE) up
	$(MAKE) web
