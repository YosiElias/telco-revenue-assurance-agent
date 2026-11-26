UV ?= uv

.PHONY: setup lint test test-integration helm-test demo-checks-fixture demo-checks-openshift image api-image ui-image training-image build-all-images web-bootstrap web-setup web-build web-test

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

demo-checks-fixture:
	$(UV) run telco-demo-checks --fixture

demo-checks-openshift:
	$(UV) run telco-demo-checks --live

image:
	podman build -f containers/seed/Containerfile -t telco-seed:local .

api-image:
	podman build -f containers/api/Containerfile -t telco-api:local .

ui-image:
	podman build -f containers/ui/Containerfile -t telco-ui:local .

training-image:
	podman build -f containers/training/Containerfile -t telco-model-training:local .

build-all-images: image api-image ui-image training-image

web-bootstrap:
	@test -x node_modules/.bin/pnpm || npm install --no-save --no-package-lock

web-setup: web-bootstrap
	node_modules/.bin/pnpm install --frozen-lockfile

web-build:
	npm run build

web-test:
	npm run test
