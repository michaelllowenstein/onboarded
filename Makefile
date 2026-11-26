# ─────────────────────────────────────────────────────────────────────────────
# Makefile — onboarded core targets (mirror of the justfile for machines without `just`)
#
#   make install         clean, idempotent install (paths, shell wiring, launchers, adapters, self-test)
#   make status          install health + current tenant
#   make smoke           quick battery against the current tenant
#   make test            shell suites + DBA unit tests
#   make baseline        record a Baseline run (Flotilla + ISAR)
#   make paths ARGS="fix --apply"
#
# ONBOARDED_DIR is this Makefile's own directory — never a hard-coded path, and a
# stale exported ONBOARDED_DIR is ignored. Paths outside the repo come from
# ~/.onboarded/paths.conf (docs/development/paths.md). msi-nav is not used here;
# its legacy recipes live only in the justfile (legacy-*).
# ─────────────────────────────────────────────────────────────────────────────

ONBOARDED_DIR  := $(patsubst %/,%,$(dir $(abspath $(lastword $(MAKEFILE_LIST)))))
-include $(HOME)/.onboarded/paths.conf
OB_TENANT      ?= $(or $(OB_DEFAULT_TENANT),$(if $(wildcard $(ONBOARDED_DIR)/packages/core/generated/flotilla/nav_maps.zsh),flotilla,generic))
BATS           ?= $(shell command -v bats 2>/dev/null || echo bats)
PY 	       := $(ONBOARDED_DIR)/.venv/bin/python
DBA_PY 	       := $(PY)
COMPOSE        := docker compose -f $(ONBOARDED_DIR)/deploy/local/db/docker-compose.db.yml --env-file $(ONBOARDED_DIR)/deploy/local/db/.env

.PHONY: help install install-check uninstall status generate generate-all smoke test battery baseline \
        paths db-init db-up db-down dba dba-test i

help:
	@echo "  ONBOARDED_DIR=$(ONBOARDED_DIR)  OB_TENANT=$(OB_TENANT)"
	@echo "  install install-check uninstall status generate generate-all smoke test"
	@echo "  battery ARGS=..  baseline ARGS=..  paths ARGS=..  db-init db-up db-down  dba ARGS=..  dba-test  i ARGS=.."

# PR workflow (docs/roadmap/PR_WORKFLOW.md):  make gate PR=11 FLAGS=--strict
.PHONY: gate pr
gate:
	@$(ONBOARDED_DIR)/scripts/pr.sh gate $(PR) $(FLAGS)
pr:
	@$(ONBOARDED_DIR)/scripts/pr.sh $(ARGS)

install:
	@$(ONBOARDED_DIR)/install.sh $(ARGS)

install-check:
	@$(ONBOARDED_DIR)/install.sh --check

uninstall:
	@$(ONBOARDED_DIR)/install.sh --uninstall $(ARGS)

status:
	@$(ONBOARDED_DIR)/install.sh --check

generate:
	@cd $(ONBOARDED_DIR) && $(PY) packages/core/scripts/validate_domain.py --tenant $(OB_TENANT)
	@cd $(ONBOARDED_DIR) && $(PY) packages/core/scripts/generate_adapters.py --tenant $(OB_TENANT)

generate-all:
	@cd $(ONBOARDED_DIR) && $(PY) packages/core/scripts/validate_domain.py --all
	@cd $(ONBOARDED_DIR) && $(PY) packages/core/scripts/generate_adapters.py --all

smoke:
	@zsh $(ONBOARDED_DIR)/packages/cli/tests/battery/ob_battery.zsh --tenant $(OB_TENANT) --max 3 --quiet

test:
	@$(BATS) $(ONBOARDED_DIR)/packages/cli/tests/bats/nav/test_nav_generic.bats --formatter tap
	@$(BATS) $(ONBOARDED_DIR)/packages/cli/tests/bats/nav/test_nav_msi.bats --formatter tap
	@$(BATS) $(ONBOARDED_DIR)/packages/cli/tests/bats/scan/test_scan_msi.bats --formatter tap
	@$(MAKE) --no-print-directory dba-test

battery:
	@zsh $(ONBOARDED_DIR)/packages/cli/tests/battery/ob_battery.zsh $(ARGS)

baseline:
	@$(ONBOARDED_DIR)/benchmarks/baseline-v1/record.sh $(ARGS)

paths:
	@$(PY) $(ONBOARDED_DIR)/packages/core/scripts/ob_paths.py $(ARGS)

db-init:
	@$(ONBOARDED_DIR)/deploy/local/db/init-local-db.sh

db-up:
	@$(COMPOSE) up -d

db-down:
	@$(COMPOSE) down

dba:
	@cd $(ONBOARDED_DIR) && OB_REPO_ROOT=$(ONBOARDED_DIR) PYTHONPATH=packages/dba/src $(DBA_PY) -m dba --tenant $(OB_TENANT) $(ARGS)

dba-test:
	@cd $(ONBOARDED_DIR)/packages/dba && $(DBA_PY) -m pytest -q

i:
	@$(PY) $(ONBOARDED_DIR)/packages/core/scripts/ob_instance.py $(ARGS)

# ── MVP (mirrors justfile) ──────────────────────────────────────────────────
MVP_PY := $(shell [ -x .venv/bin/python ] && echo .venv/bin/python || echo python3)
MVP_PATH := $(ONBOARDED_DIR)/packages/api/src:$(ONBOARDED_DIR)/packages/dba/src:$(ONBOARDED_DIR)/packages/admin-cli/src
.PHONY: api admin portal mvp-test mvp-up mvp-down
api:
	@cd $(ONBOARDED_DIR) && PYTHONPATH=$(MVP_PATH) $(MVP_PY) -m onboarded_api --reload
admin:
	@cd $(ONBOARDED_DIR) && PYTHONPATH=$(MVP_PATH) $(MVP_PY) -m onboarded_admin $(ARGS)
portal:
	@cd $(ONBOARDED_DIR) && python3 packages/core/scripts/generate_adapters.py --all --ts-only >/dev/null && npx nx serve @onboarded/portal
mvp-test:
	@cd $(ONBOARDED_DIR)/packages/api && $(MVP_PY) -m pytest -q
	@cd $(ONBOARDED_DIR)/packages/admin-cli && $(MVP_PY) -m pytest -q
	@cd $(ONBOARDED_DIR)/packages/dba && $(MVP_PY) -m pytest -q
mvp-up:
	@cd $(ONBOARDED_DIR) && docker compose up --build -d
mvp-down:
	@cd $(ONBOARDED_DIR) && docker compose down
