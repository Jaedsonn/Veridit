.DEFAULT_GOAL := help
.PHONY: help install keys up down reset logs db dev dev-worker dev-web migrate migration test lint format check \
	redis-test dlq-replay db-test db-test-contract db-test-migrations _migrations-check cov audit-tail \
	storage-test-lock storage-test-s3 backup-evidences audit-anchor

# Variáveis da linha de comando vão para o ambiente das receitas, e exportar expande o valor:
# um m='$(shell ...)' executaria. As receitas leem m e s por $(value), nunca do ambiente
unexport m s n

SERVICES := gateway auth notification monitoring payment storage capture
# Serviço com banco é o que tem alembic.ini
DB_SERVICES := $(patsubst services/%/alembic.ini,%,$(wildcard services/*/alembic.ini))

# Portas do `make dev`; no compose todos escutam na 8000
PORT_gateway := 8080
PORT_auth := 8001
PORT_notification := 8002
PORT_monitoring := 8003
PORT_payment := 8004
PORT_storage := 8005
PORT_capture := 8006

# O IP real do gateway vem do TRUSTED_PROXIES; o uvicorn não reescreve o peer pelo XFF
DEV_FLAGS_gateway := --no-proxy-headers

# Usuário de runtime, variável do .env com a senha dele e banco (padrão veriditi)
DB_USER_auth := auth_svc
DB_USER_notification := notification_svc
DB_USER_monitoring := veriditi_logs_writer
DB_USER_payment := payment_svc
DB_USER_storage := storage_svc
DB_USER_capture := capture_svc
DB_PASS_auth := AUTH_DB_PASSWORD
DB_PASS_notification := NOTIFICATION_DB_PASSWORD
DB_PASS_monitoring := LOGS_DB_PASSWORD
DB_PASS_payment := PAYMENT_DB_PASSWORD
DB_PASS_storage := STORAGE_DB_PASSWORD
DB_PASS_capture := CAPTURE_DB_PASSWORD
DB_NAME_monitoring := veriditi_logs

empty :=
space := $(empty) $(empty)
need_s = $(if $(filter $(s),$(SERVICES)),,$(error use s=<$(subst $(space),|,$(SERVICES))>))
need_db_s = $(if $(filter $(s),$(DB_SERVICES)),,$(error use s=<$(subst $(space),|,$(DB_SERVICES))>))

# Lê uma chave sem executar o .env: o ambiente vence, senão a última linha KEY= sem \r e
# sem aspas envolventes (o .env.example proíbe comentário na linha e export)
env_get = env_get() { printenv "$$1" || { [ -f .env ] && grep -E "^$$1=" .env | tail -n 1 | \
	cut -d= -f2- | sed -e "s/\r$$//" -e "s/^\"\(.*\)\"$$/\1/" -e "s/^'\(.*\)'$$/\1/"; }; };

# O resto do .env (DB_HOST, DB_PORT, DB_MIGRATOR_PASSWORD...) o pydantic lê sozinho
svc_env = $(if $(DB_USER_$(s)),$(env_get) export DB_NAME=$(or $(DB_NAME_$(s)),veriditi) \
	DB_USER=$(DB_USER_$(s)) DB_MIGRATOR_USER=migrator \
	DB_PASSWORD="$$(env_get $(DB_PASS_$(s)))";)

help:
	@grep -E '^[a-zA-Z-][a-zA-Z_-]*:.*?## ' $(MAKEFILE_LIST) | \
		awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-20s\033[0m %s\n", $$1, $$2}'

install: ## Instala dependências e cria o .env a partir do .env.example, com o par RS256 e as chaves do CPF
	@test -f .env || cp .env.example .env
	npm install
	uv sync
	uv run python scripts/jwt_keys.py

keys: ## Gera o par RS256 e as chaves do CPF no .env (force=1 troca só o par)
	@test -f .env || cp .env.example .env
	uv run python scripts/jwt_keys.py $(if $(force),--force)

up: ## Sobe o stack completo e espera todos ficarem saudáveis
	docker compose up -d --build --wait

# Parar e ler logs não depende das senhas: o .env.example só preenche o que falta no .env,
# que vem por último e vence (inclusive COMPOSE_PROJECT_NAME)
compose_any = docker compose --env-file .env.example $(if $(wildcard .env),--env-file .env)

down: ## Para o stack, inclusive containers de serviços que saíram do compose (mantém o volume)
	$(compose_any) down --remove-orphans

reset: ## Apaga os volumes do MySQL e do MinIO: reaplica o init, as migrations e o bucket
	$(compose_any) down -v --remove-orphans

logs: ## Acompanha os logs do stack
	$(compose_any) logs -f

# Roda scripts/audit_tail.py dentro do monitoring (token e rede interna já estão lá); n é
# lido por $(value), como m, para o make não expandir a entrada
audit-tail: ## Acompanha a trilha de auditoria (n=<qtd> eventos do histórico, padrão 10)
	@$(compose_any) exec -e AUDIT_N='$(subst ','\'',$(value n))' monitoring \
		python -u -c "$$(cat scripts/audit_tail.py)"

audit-anchor: ## Confere a cadeia de hash da auditoria e manda a âncora aos admins (agende no cron)
	$(compose_any) exec monitoring python -m monitoring_service.anchor

db: ## Sobe só o MySQL no Docker
	docker compose up -d --wait mysql

dev: ## Serviço com hot reload (s=gateway|auth|notification|monitoring|payment|storage|capture)
	$(need_s)@$(svc_env) uv run uvicorn $(s)_service.main:create_app --factory --reload \
		--port $(PORT_$(s)) --reload-dir services/$(s)/src --reload-dir libs/python/common/src \
		$(DEV_FLAGS_$(s))

dev-worker: s := capture
dev-worker: ## Worker de captura (fila capture:jobs no Redis do compose)
	@$(svc_env) uv run arq capture_service.worker.WorkerSettings

dev-web: ## Web com hot reload
	npm run dev:web

migrate: ## Aplica as migrations (s=<serviço> ou todos os serviços com banco)
ifdef s
	$(need_db_s)@$(svc_env) uv run alembic -c services/$(s)/alembic.ini upgrade head
else
	@for svc in $(DB_SERVICES); do $(MAKE) --no-print-directory migrate s=$$svc || exit 1; done
endif

# Id sequencial de 4 dígitos (§11) a partir do nome YYYYMMDD_<rev>_<slug>.py; m vai entre
# aspas simples com $(value) para nem o make nem o sh interpretarem a mensagem
migration: ## Nova revisão autogerada com id sequencial (s=<serviço> m="mensagem")
	$(need_db_s)$(if $(value m),,$(error use m="mensagem"))@$(svc_env) \
	rev=$$(ls services/$(s)/migrations/versions | \
		sed -n 's/^[0-9]\{8\}_\([0-9]\{4\}\)_.*\.py$$/\1/p' | sort -n | tail -n 1); \
	rev=$$(printf '%04d' "$$(expr "$${rev:-0}" + 1)"); \
	uv run alembic -c services/$(s)/alembic.ini revision --autogenerate --rev-id "$$rev" \
		-m '$(subst ','\'',$(value m))'

test: ## Testes Python sem MySQL (s=<serviço> opcional)
	uv run pytest $(if $(s),services/$(s))

# Cobertura mínima por alvo (RNF05); o CI roda este mesmo comando na matriz
COV_TARGETS := $(SERVICES) common
COV_MIN ?= 70
COV_PATH_common := libs/python/common
COV_PKG_common := veriditi_common
# Exatamente um alvo: com dois, o pytest receberia um caminho e um pacote tortos
need_cov_s = $(if $(and $(filter 1,$(words $(s))),$(filter $(s),$(COV_TARGETS))),,\
	$(error use s=<$(subst $(space),|,$(COV_TARGETS))>))

cov: ## Testes com cobertura mínima de 70% (s=<serviço>|common ou todos)
ifdef s
	$(need_cov_s)uv run pytest $(or $(COV_PATH_$(s)),services/$(s)) \
		--cov=$(or $(COV_PKG_$(s)),$(s)_service) --cov-report=term-missing \
		--cov-fail-under=$(COV_MIN) -rs
else
	@for target in $(COV_TARGETS); do \
		$(MAKE) --no-print-directory cov s=$$target || exit 1; \
	done
endif

# MySQL descartável na 3317 com docker/mysql/init (mesmo comando local e no CI, ADR-023)
DB_TEST := veriditi-db-test
DB_CONTRACT_ENV := CONTRACT_DB_PORT=3317 DB_MIGRATOR_PASSWORD=m AUTH_DB_PASSWORD=a \
	NOTIFICATION_DB_PASSWORD=n PAYMENT_DB_PASSWORD=p STORAGE_DB_PASSWORD=s CAPTURE_DB_PASSWORD=c LOGS_DB_PASSWORD=l

define db_test_up
	@docker rm -f $(DB_TEST) >/dev/null 2>&1 || true
	docker run --rm -d --name $(DB_TEST) -p 127.0.0.1:3317:3306 \
		-e MYSQL_ROOT_PASSWORD=root -e MYSQL_DATABASE=veriditi $(addprefix -e ,$(DB_CONTRACT_ENV)) \
		-v "$(CURDIR)/docker/mysql/init:/docker-entrypoint-initdb.d:ro" \
		mysql:8.4 --default-time-zone=+00:00 >/dev/null
	@# TCP só responde depois do initdb (o servidor temporário roda sem rede)
	@for i in $$(seq 1 60); do \
		docker exec $(DB_TEST) mysql -uroot -proot -h127.0.0.1 -e 'SELECT 1' >/dev/null 2>&1 \
			&& exit 0; \
		sleep 2; \
	done; echo "MySQL de teste não respondeu"; docker rm -f $(DB_TEST) >/dev/null; exit 1
endef

db_test_down = docker rm -f $(DB_TEST) >/dev/null

db-test: db-test-contract db-test-migrations redis-test ## Tudo que precisa de MySQL e Redis reais (roda no CI)

# Redis descartável na 6390 para o relay e os consumidores (ADR-031); mesma imagem do compose
REDIS_TEST := veriditi-redis-test
REDIS_TEST_IMAGE ?= redis:8.4-alpine

redis-test: ## Testes marcados como redis (relay, consumidor, DLQ) contra um Redis real
	@docker rm -f $(REDIS_TEST) >/dev/null 2>&1 || true
	docker run --rm -d --name $(REDIS_TEST) -p 127.0.0.1:6390:6379 $(REDIS_TEST_IMAGE) >/dev/null
	@for i in $$(seq 1 30); do docker exec $(REDIS_TEST) redis-cli ping >/dev/null 2>&1 && break; sleep 1; done
	@TEST_REDIS_URL=redis://127.0.0.1:6390/0 uv run pytest -m redis; status=$$?; \
		docker rm -f $(REDIS_TEST) >/dev/null; exit $$status

# Devolve ao stream as mensagens da DLQ: make dlq-replay stream=events.audit [n=100]
dlq-replay: ## Reenvia a DLQ de um stream (stream=events.audit|events.notifications)
	@test -n "$(stream)" || { echo "uso: make dlq-replay stream=events.audit [n=100]"; exit 1; }
	uv run python scripts/dlq_replay.py $(stream) $(if $(n),--count $(n)) $(if $(url),--url $(url))

db-test-contract: ## Contrato do banco e testes marcados como mysql
	$(db_test_up)
	@$(DB_CONTRACT_ENV) uv run pytest -m mysql; status=$$?; $(db_test_down); exit $$status

db-test-migrations: ## heads, upgrade, check, downgrade e upgrade de cada serviço com banco
	$(db_test_up)
	@status=0; for svc in $(DB_SERVICES); do \
		$(MAKE) --no-print-directory _migrations-check s=$$svc || { status=1; break; }; \
	done; $(db_test_down); exit $$status

# Variáveis exportadas valem mais que o .env lido pelo pydantic
_migrations-check:
	$(need_db_s)@echo "==> $(s)"; \
	export DB_HOST=127.0.0.1 DB_PORT=3317 DB_MIGRATOR_USER=migrator DB_MIGRATOR_PASSWORD=m \
		DB_NAME=$(or $(DB_NAME_$(s)),veriditi) DB_USER=$(DB_USER_$(s)); \
	a="uv run alembic -c services/$(s)/alembic.ini"; \
	n=$$($$a heads | grep -c .); [ $$n -le 1 ] || { echo "$(s): $$n heads"; exit 1; }; \
	$$a upgrade head && $$a check && $$a downgrade base && $$a upgrade head || exit 1; \
	vt=$$(docker exec $(DB_TEST) mysql -uroot -proot -N -e "SELECT COUNT(*) FROM \
		information_schema.TABLES WHERE TABLE_SCHEMA='$$DB_NAME' \
		AND TABLE_NAME='alembic_version_$(s)'" 2>/dev/null); \
	[ "$$vt" = 1 ] || { echo "$(s): falta alembic_version_$(s) em $$DB_NAME (VERSION_TABLE)"; exit 1; }

# MinIO descartável numa rede própria: init.sh + test-object-lock.sh (mesmo comando no CI,
# que compila a imagem antes com cache e passa STORAGE_BUILD=0)
STORAGE_TEST := veriditi-storage-test
STORAGE_TEST_ENV := -e MINIO_URL=http://$(STORAGE_TEST):9000 -e MINIO_ROOT_USER=teste-root \
	-e MINIO_ROOT_PASSWORD=teste-root-senha -e STORAGE_S3_ACCESS_KEY=storage-svc \
	-e STORAGE_S3_SECRET_KEY=teste-storage-senha -e EVIDENCE_RETENTION_DAYS=1

# Sobe o MinIO e roda o init.sh; a porta 9100 só serve ao storage-test-s3
define storage_test_up
	$(if $(filter 0,$(STORAGE_BUILD)),,DOCKER_BUILDKIT=1 docker build -q -t veriditi-minio docker/minio >/dev/null)
	@docker rm -f $(STORAGE_TEST) >/dev/null 2>&1 || true
	@docker network rm $(STORAGE_TEST) >/dev/null 2>&1 || true
	@docker network create $(STORAGE_TEST) >/dev/null
	@docker run --rm -d --name $(STORAGE_TEST) --network $(STORAGE_TEST) -p 127.0.0.1:9100:9000 \
		-e MINIO_ROOT_USER=teste-root -e MINIO_ROOT_PASSWORD=teste-root-senha \
		veriditi-minio >/dev/null
	@for i in $$(seq 1 30); do docker exec $(STORAGE_TEST) mc ready local >/dev/null 2>&1 && break; sleep 1; done
endef

storage_test_down = docker rm -f $(STORAGE_TEST) >/dev/null; docker network rm $(STORAGE_TEST) >/dev/null
storage_test_run = docker run --rm --network $(STORAGE_TEST) $(STORAGE_TEST_ENV) veriditi-minio sh -c

storage-test-lock: ## Prova o Object Lock das provas num MinIO descartável (roda no CI)
	$(storage_test_up)
	@status=0; \
	$(storage_test_run) 'sh /opt/veriditi/init.sh && sh /opt/veriditi/test-object-lock.sh' || status=1; \
	$(storage_test_down); exit $$status

storage-test-s3: ## Adapter S3 do storage contra um MinIO descartável (roda no CI)
	$(storage_test_up)
	@status=0; \
	$(storage_test_run) 'sh /opt/veriditi/init.sh' >/dev/null && \
	STORAGE_TEST_S3_ENDPOINT=http://127.0.0.1:9100 STORAGE_S3_SECRET_KEY=teste-storage-senha \
		uv run pytest -m minio services/storage || status=1; \
	$(storage_test_down); exit $$status

backup-evidences: ## Espelha o bucket das provas no destino BACKUP_S3_* do .env (agende no cron)
	$(compose_any) run --rm --no-deps minio-init sh /opt/veriditi/backup.sh

lint: ## ruff, mypy e lint/typecheck da web
	uv run ruff check .
	uv run ruff format --check .
	uv run mypy services/*/src libs/python/*/src
	npm run lint:web
	npm run typecheck:web

format: ## Formata o código Python
	uv run ruff check --fix .
	uv run ruff format .

check: lint test ## lint + test
