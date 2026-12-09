# Deployment Make fragment for the telco-revenue-assurance-agent quickstart.
# Owned by the Helm integration; silently included by the root Makefile.
#
# Every cluster interaction is expressed as Helm — no target (and no agent)
# runs oc or kubectl. Secrets arrive at install time as --set values from
# the invoking environment; committed chart defaults stay empty.

# --- Deploy-time credentials (supplied at install, never committed) ----------
# PostgreSQL (pgvector Secret), S4 (aws-compatible-storage) and the
# HuggingFace token for the gated meta-llama repository.
PG_USER ?=
PG_PASSWORD ?=
PG_DATABASE ?=
S3_ACCESS_KEY ?=
S3_SECRET_KEY ?=
HF_TOKEN ?=

# --- Image publishing ---------------------------------------------------------
# Images are tagged <IMAGE_PREFIX>-<component>:$(VERSION) and default to the
# project's quay.io namespace (build-all-images / push-all-images).
IMAGE_PREFIX ?= $(REGISTRY)/rh-ai-quickstart/telco-revenue-assurance-agent

# The shared build-context exclusions keep local dev artifacts (workspace
# .venv, node_modules, dist) out of every image build.
IGNOREFILE := containers/build-context.ignore

# Readiness budget for the first-deploy vLLM weight download (~16GB bf16):
# the connectivity test pod polls the backend's readiness endpoint, which
# itself requires ogx-ai /v1/health 200 (OGX serves it only once its
# wait-for-models init container has seen the model), bounded by the pod's
# 1800s activeDeadlineSeconds.
MODEL_WAIT_TIMEOUT ?= 31m

# Helm upgrade --install waits for every post-install/upgrade hook Job to
# complete (weights 10-40: db-migration -> seed -> churn/fraud/qoe training ->
# InferenceServices). The observed chain runs well past helm's 5m default —
# the longest hook (qoe-train) carries a 3600s activeDeadlineSeconds — so the
# wait must outlive the chart's own hook deadlines, not the default.
HELM_TIMEOUT ?= 65m

IMAGE_COMPONENTS := api ui datagen mlserver-sklearn churn-train fraud-train qoe-train qoe-serve

.PHONY: deploy undeploy verify-deploy model-install model-wait build-all-images push-all-images render-check scan-chart-forbidden

deploy: helm-depend ## Install/upgrade the release (credentials via PG_*/S3_*/HF_TOKEN variables)
	@# --- Pre-flight: fail BEFORE helm install on the invalid combinations ---
	@if [ -z "$(LLM_URL)" ]; then \
		if [ -z "$(HF_TOKEN)" ]; then \
			echo "ERROR: llm-service serves meta-llama/Llama-3.1-8B-Instruct (a gated" >&2; \
			echo "HuggingFace repository) with an empty llm-service.secret.hf_token." >&2; \
			echo "Supply HF_TOKEN=<token> (or LLM_URL=<remote endpoint> for the" >&2; \
			echo "remote-LLM fallback profile)." >&2; \
			exit 1; \
		fi \
	fi
	@if [ -z "$(PG_USER)" ] || [ -z "$(PG_PASSWORD)" ] || [ -z "$(PG_DATABASE)" ]; then \
		echo "ERROR: the PostgreSQL credentials are required at install time:" >&2; \
		echo "supply PG_USER, PG_PASSWORD and PG_DATABASE (pgvector.secret.*)." >&2; \
		exit 1; \
	fi
	@if [ -z "$(S3_ACCESS_KEY)" ] || [ -z "$(S3_SECRET_KEY)" ]; then \
		echo "ERROR: the S4 credentials are required at install time:" >&2; \
		echo "supply S3_ACCESS_KEY and S3_SECRET_KEY (aws-compatible-storage.s3.*)." >&2; \
		exit 1; \
	fi
	$(HELM) upgrade --install $(RELEASE) chart/ --namespace $(NAMESPACE) --create-namespace \
		--timeout $(HELM_TIMEOUT) \
		--set pgvector.secret.user=$(PG_USER) \
		--set pgvector.secret.password=$(PG_PASSWORD) \
		--set pgvector.secret.dbname=$(PG_DATABASE) \
		--set aws-compatible-storage.s3.accessKeyId=$(S3_ACCESS_KEY) \
		--set aws-compatible-storage.s3.secretAccessKey=$(S3_SECRET_KEY) \
		--set llm-service.secret.hf_token=$(HF_TOKEN) \
		--set api.image.tag=$(VERSION) \
		--set ui.image.tag=$(VERSION) \
		--set datagen.image.tag=$(VERSION) \
		--set modelServing.mlserverImage.tag=$(VERSION) \
		--set churn.image.tag=$(VERSION) \
		--set fraud.image.tag=$(VERSION) \
		--set qoe.trainImage.tag=$(VERSION) \
		--set qoe.serveImage.tag=$(VERSION) \
		--set-string ogx-ai.podAnnotations.rollme=$$(date +%s) \
		$(REMOTE_PROFILE_SETS) \
		$(PULL_SECRET_SETS)
	@# NOTE (ogx-ac-4): the ogx-ai chart carries no checksum/config annotation,
	@# so a run-config change would not restart the pod on upgrade — the
	@# rollme annotation above restarts deploy/ogx-ai on every deploy.
	@# NOTE: llm-service's vllm-chat-templates ConfigMap and huggingface-secret
	@# are lookup-guarded (created only when absent). After a chart upgrade
	@# that changes chat templates or the token, delete the vllm-chat-templates
	@# ConfigMap (and the huggingface-secret) before re-deploying so they are
	@# re-rendered — cluster-side cleanup, deliberately not done from here.

# Remote-LLM fallback profile: applied only when LLM_URL is set (the
# on-cluster model is disabled and OGX registers the remote endpoint; the
# registered model_id is unchanged unless MODEL_NAME overrides it — no
# application code changes either way).
REMOTE_PROFILE_SETS = $(if $(LLM_URL),\
  -f chart/values-remote-llm.yaml \
  --set ogx-ai.models.llama-3-1-8b-instruct.url=$(LLM_URL) \
  --set ogx-ai.models.llama-3-1-8b-instruct.apiToken=$(LLM_API_TOKEN) \
  $(MODEL_NAME_SETS),)

# Optional remote model-id override: set MODEL_NAME when the remote endpoint
# serves an id other than the chart default (meta-llama/Llama-3.1-8B-Instruct).
# The served-model-name must equal the id OGX registers (contracts/
# llm-inference.json "served model identity"), and the api's AGENT_MODEL_ID
# candidate must resolve against the same registration — both are repointed
# together. Only ever applied inside the remote-LLM profile above.
MODEL_NAME_SETS = $(if $(MODEL_NAME),\
  --set ogx-ai.models.llama-3-1-8b-instruct.id=$(MODEL_NAME) \
  --set api.ogx.modelId=llama-3-1-8b-instruct/$(MODEL_NAME),)

# Optional registry pull secret: set PULL_SECRET to the name of a
# dockerconfigjson Secret that already exists in the target namespace
# (created cluster-side, e.g. from a podman/quay login:
#   oc create secret generic <name> --from-file=.dockerconfigjson=<auth.json>
#      --type=kubernetes.io/dockerconfigjson -n <namespace>)
# when the component images live in a private registry. Wired into every
# workload pod spec and both ServingRuntimes via global.imagePullSecrets.
# Applies to both LLM profiles.
PULL_SECRET_SETS = $(if $(PULL_SECRET),\
  --set 'global.imagePullSecrets[0].name=$(PULL_SECRET)',)

undeploy: ## Uninstall the release (hooks and hook-owned resources go with it)
	$(HELM) uninstall $(RELEASE) --namespace $(NAMESPACE)

model-install: deploy ## Deploy the release including the vLLM model (starts the weight download)

model-wait: ## Wait for the LLM to be ready (first-deploy budget: 25-30 minutes)
	$(HELM) test $(RELEASE) --namespace $(NAMESPACE) --timeout $(MODEL_WAIT_TIMEOUT)

verify-deploy: ## Post-install health check (OGX + backend health through Helm)
	$(HELM) status $(RELEASE) --namespace $(NAMESPACE)
	$(HELM) test $(RELEASE) --namespace $(NAMESPACE) --timeout $(MODEL_WAIT_TIMEOUT)

render-check: ## Assert the rendered chart against the pinned wiring (make helm-template + assertions)
	$(UV) run python chart/scripts/render-check.py --namespace $(NAMESPACE)

scan-chart-forbidden: ## Fail on the spec's forbidden strings inside chart/ (placeholder-free)
	@if git grep -InE "$(FORBIDDEN_STRINGS)" -- chart; then \
		echo "ERROR: forbidden strings found in chart/ (see matches above)" >&2; exit 1; \
	else \
		echo "chart forbidden-string scan: clean"; \
	fi

build-all-images: ## Build every Containerfile (8 images), tagged $(IMAGE_PREFIX)-<name>:$(VERSION)
	@for component in $(IMAGE_COMPONENTS); do \
		echo "== building $(IMAGE_PREFIX)-$$component:$(VERSION)"; \
		podman build \
			-f containers/$$component/Containerfile \
			--ignorefile $(IGNOREFILE) \
			-t $(IMAGE_PREFIX)-$$component:$(VERSION) \
			. || exit 1; \
	done

push-all-images: ## Push every built image (never pushes a stale or unbuilt one)
	@for component in $(IMAGE_COMPONENTS); do \
		image=$(IMAGE_PREFIX)-$$component:$(VERSION); \
		if ! podman image exists "$$image"; then \
			echo "ERROR: $$image has not been built (run make build-all-images)" >&2; exit 1; \
		fi; \
		echo "== pushing $$image"; \
		podman push "$$image" || exit 1; \
	done
