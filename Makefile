# Telco Revenue Assurance Agent — workspace Makefile
#
# Targets are the only supported entry point (see CONVENTIONS.md): anything
# worth running twice is a target here, never a command in a README. No target
# shells out to oc or kubectl — every cluster interaction is expressed as Helm.

.DEFAULT_GOAL := help

# --- Deploy-time configuration (consumed by the deployment Make fragment) ----
# None of these carries a secret; secrets arrive at install time via
# Kubernetes Secrets referenced from the chart.
NAMESPACE ?= telco-revenue-assurance-agent
RELEASE ?= $(NAMESPACE)
REGISTRY ?= quay.io
VERSION ?= 0.1.0
LLM ?= llama-3-1-8b-instruct
LLM_ID ?= meta-llama/Llama-3.1-8B-Instruct
LLM_URL ?=
LLM_API_TOKEN ?=

# --- Toolchain ----------------------------------------------------------------
UV ?= uv
HELM ?= helm
PNPM_VERSION ?= 10.34.9
PNPM_BOOTSTRAP_DIR := .pnpm-bootstrap
PNPM_BOOTSTRAP := $(PNPM_BOOTSTRAP_DIR)/node_modules/.bin/pnpm
# Prefer a pnpm on PATH; fall back to the private bootstrap copy `make setup`
# installs under .pnpm-bootstrap/ (gitignored) when pnpm is absent.
PNPM ?= $(shell command -v pnpm 2>/dev/null || printf '%s' $(PNPM_BOOTSTRAP))
# Bin dir of the pnpm binary $(PNPM) resolves to, absolute so it stays valid
# after any `cd` inside a recipe. Turbo spawns package scripts through the
# packageManager binary, which it resolves from PATH — so when pnpm exists
# only as the private bootstrap copy, its bin dir must be on PATH for every
# recipe that invokes pnpm/turbo. Exported to all recipe shells below.
PNPM_BIN_DIR := $(abspath $(dir $(PNPM)))
export PATH := $(PNPM_BIN_DIR):$(PATH)

RUFF_CONFIG := packages/configs/ruff.toml
MYPY_CONFIG := packages/configs/pyproject.toml
SECRET_RENDERED := .tmp/verify-secrets-rendered.yaml

# Forbidden strings from the implementation spec. This Makefile is excluded
# from its own scan (the pattern list would match itself). chart/ is scanned
# like every other first-party surface. The remaining exclusions are files
# owned by later phases (README/LICENSE/docs), vendored third-party sources,
# factory bookkeeping, generated lockfiles, and this scan's own definition.
FORBIDDEN_STRINGS := ai-quickstart-template|my-quickstart|CONTRIBUTOR_NAME|TODO|FIXME|s4admin|s4secret|changeme
SCAN_EXCLUDES := ':!README.md' ':!LICENSE' ':!docs' ':!vendor' ':!.qs-factory' ':!uv.lock' ':!pnpm-lock.yaml' ':!Makefile'
SECRET_LITERAL_RE := (password|passwd|secret|token|api[_-]?key|access[_-]?key|credentials)[[:space:]]*[:=][[:space:]]*[A-Za-z0-9/_+.=-]{8,}

.PHONY: help setup format lint typecheck test db-upgrade check-generated check-lockfiles verify-secrets scan-forbidden helm-depend helm-lint helm-template

help: ## List the available targets
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  %-20s %s\n", $$1, $$2}'

setup: ## Install every dependency (uv sync + pnpm install); idempotent
	$(UV) sync
	@if ! command -v pnpm >/dev/null 2>&1 && [ ! -x $(PNPM_BOOTSTRAP) ]; then \
		echo "setup: pnpm not on PATH; bootstrapping a private copy under $(PNPM_BOOTSTRAP_DIR)/"; \
		npm install --prefix $(PNPM_BOOTSTRAP_DIR) --no-save pnpm@$(PNPM_VERSION); \
	fi
	$(PNPM) install

format: ## Auto-format Python sources with ruff
	$(UV) run ruff check --fix --config $(RUFF_CONFIG) .
	$(UV) run ruff format --config $(RUFF_CONFIG) .

lint: scan-forbidden ## Run every linter and formatter check across the workspace
	$(UV) run ruff check --config $(RUFF_CONFIG) .
	$(UV) run ruff format --check --config $(RUFF_CONFIG) .
	$(PNPM) run lint
	$(PNPM) run format:check

typecheck: ## Run workspace type checks (mypy, turbo type-check)
	$(UV) run mypy --config-file $(MYPY_CONFIG) packages
	$(PNPM) run type-check

test: ## Run unit and contract tests across the workspace
	$(UV) run pytest
	$(PNPM) run test

db-upgrade: ## Apply the database schema migrations (bounded wait, then alembic upgrade head)
	$(UV) run --package data python -m data.migrate

# Regenerates the UI's committed API types from the frozen contract and
# requires a zero diff, mirroring the ui package's `generate:api` script
# (same generator, same shared prettier config) but into scratch space —
# the candidate file is never rewritten. The scratch dir is created by
# mktemp OUTSIDE the repo: prettier silently skips gitignored paths, so an
# in-repo scratch dir under a gitignored path would never be normalized.
# Steps are chained with && inside one shell so any failure fails the target.
check-generated: ## Regenerate UI types from contracts/openapi.yaml and diff (zero diff required)
	@if [ ! -f packages/ui/src/api/types.ts ]; then \
		echo "check-generated: no committed generated interfaces yet (packages/ui not built); nothing to compare"; \
	else \
		scratch=$$(mktemp -d) && \
		trap 'rm -rf "$$scratch"' EXIT && \
		cd packages/ui && \
		./node_modules/.bin/openapi-typescript ../../contracts/openapi.yaml --output "$$scratch/types.ts" && \
		./node_modules/.bin/prettier --config ../configs/.prettierrc.json --write "$$scratch/types.ts" && \
		diff -u src/api/types.ts "$$scratch/types.ts" && \
		echo "check-generated: committed UI types match contracts/openapi.yaml"; \
	fi

check-lockfiles: ## Fail if committed lockfiles are out of sync with manifests
	$(UV) lock --check
	$(PNPM) install --frozen-lockfile

# Both scan legs drop comment lines and checksum/* pod-annotation keys: Helm
# renders checksum/secret (and friends) as a sha256 of the referenced
# Secret's content so pods restart when it changes — a legitimate derived
# value, not a credential literal.
verify-secrets: ## Fail on credential literals in chart sources or rendered output
	@mkdir -p .tmp
	$(HELM) template $(RELEASE) chart/ --namespace $(NAMESPACE) > $(SECRET_RENDERED)
	@echo "verify-secrets: scanning chart sources and the rendered release for credential literals"
	@if git grep -InE "$(SECRET_LITERAL_RE)" -- chart | grep -vE '^[^:]+:[0-9]+:([[:space:]]*#|[[:space:]]*checksum/)'; then \
		echo "ERROR: possible credential literal in committed chart sources (see matches above)" >&2; exit 1; \
	fi
	@if grep -nE "$(SECRET_LITERAL_RE)" $(SECRET_RENDERED) | grep -vE '^[0-9]+:([[:space:]]*#|[[:space:]]*checksum/)'; then \
		echo "ERROR: possible credential literal in the rendered release (see matches above)" >&2; exit 1; \
	fi
	@rm -f $(SECRET_RENDERED)
	@echo "verify-secrets: clean"

scan-forbidden: ## Fail on the spec's forbidden strings outside their owning scopes
	@if git grep -InE "$(FORBIDDEN_STRINGS)" -- . $(SCAN_EXCLUDES); then \
		echo "ERROR: forbidden strings found (see matches above)" >&2; exit 1; \
	else \
		echo "forbidden-string scan: clean"; \
	fi

helm-depend: ## helm dependency update in chart/
	$(HELM) dependency update chart/ --namespace $(NAMESPACE)

helm-lint: ## helm lint chart/
	$(HELM) lint chart/ --namespace $(NAMESPACE)

helm-template: ## helm template chart/ with committed defaults (no --set required)
	$(HELM) template $(RELEASE) chart/ --namespace $(NAMESPACE)

# Deployment targets (deploy, undeploy, verify-deploy, build-all-images, ...)
# are owned by the Helm integration and ship in deployment.mk at the repo root.
# The include is silent until that fragment lands.
-include deployment.mk
