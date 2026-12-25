PY ?= .venv/bin/python
export DEMO_MODE ?= true
.PHONY: bootstrap dev stop migrate test test-security test-e2e lint openapi demo-seed console build backup airgap load

bootstrap:            ## bağımlılıkları kur
	python3 -m venv .venv && .venv/bin/pip install -q -e "services/api[dev]" -e packages/python-sdk
	cd apps/web-console && npm ci
dev:                  ## API + worker + demo model (PostgreSQL, Redis, NATS çalışıyor olmalı)
	PATH="$(CURDIR)/.venv/bin:$$PATH" ./scripts/dev-local.sh start
stop:
	./scripts/dev-local.sh stop
console:              ## konsolu geliştirme modunda aç
	cp apps/web-widget/widget.js apps/web-console/public/widget.js && cd apps/web-console && npm run dev
migrate:
	cd services/api && $(abspath $(PY)) -m ailon.core.migrate
demo-seed:            ## IT Service Desk demo verisi (yalnızca geliştirme)
	cd services/api && $(abspath $(PY)) -m ailon.seed demo --history
test:
	$(PY) -m pytest
test-security:
	$(PY) -m pytest tests/security
test-e2e:
	$(PY) tests/e2e/console_e2e.py
lint:
	$(PY) -m ruff check --config services/api/pyproject.toml services tests packages/python-sdk
	cd apps/web-console && npx tsc --noEmit
openapi:              ## yayımlanan sözleşmeyi güncelle
	cd services/api && $(abspath $(PY)) -c "import json; from ailon.main import app; open('../../docs/api/openapi.json','w').write(json.dumps(app.openapi(), ensure_ascii=False, indent=1))"
build:
	docker compose build migrate web
backup:
	./deploy/backup.sh
airgap:
	./infrastructure/airgap/bundle.sh
