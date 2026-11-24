UV ?= uv

.PHONY: setup lint test test-integration helm-test image

setup:
	$(UV) sync --all-groups

lint:
	$(UV) run ruff check .

test:
	$(UV) run pytest -q

test-integration:
	@test -n "$${TEST_DATABASE_URL}" || (echo "TEST_DATABASE_URL is required" >&2; exit 2)
	$(UV) run pytest packages/data-store/tests/integration/test_seed_and_fetch.py -q

helm-test:
	$(UV) run pytest packages/data-store/tests/integration/test_chart.py -q

image:
	podman build -f containers/seed/Containerfile -t telco-seed:local .
