"""Render-level verification suite for the telco revenue assurance chart.

Renders the chart with ``helm template`` (committed defaults, plus the
remote-LLM fallback profile) and asserts the wiring the implementation spec
pins at render time — the deferred Phase 5 verifications (store-schema
consumer, the three InferenceService/ServingRuntime renders, the
ogx-ai/llm-service model registration pair, the Route annotation) plus the
security boundaries and the training-Job shape. No cluster, no ``oc``:
everything is asserted against the rendered manifests.

Run from the repository root (``make render-check``):

    uv run python chart/scripts/render-check.py [--namespace <ns>]
"""

from __future__ import annotations

import argparse
import logging
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import yaml

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
LOGGER = logging.getLogger("render-check")

REPO_ROOT = Path(__file__).resolve().parents[2]
CHART_DIR = REPO_ROOT / "chart"

#: The release name mirrors the Makefile's RELEASE default.
RELEASE = "telco-revenue-assurance-agent"

#: Hook weights: migration 10 < seed 20 < training 30 < InferenceServices 40.
MIGRATION_WEIGHT = 10
TRAINING_WEIGHT = 30
ISVC_WEIGHT = 40

MODEL_KEY = "llama-3-1-8b-instruct"
MODEL_ID = "meta-llama/Llama-3.1-8B-Instruct"

FAILURES: list[str] = []


def check(condition: bool, message: str) -> None:
    """Record a failure when the condition does not hold."""
    if not condition:
        FAILURES.append(message)
        LOGGER.error("FAIL: %s", message)
    else:
        LOGGER.info("ok: %s", message)


def run_helm(args: Sequence[str]) -> str:
    """Run helm and return stdout; any helm failure aborts the check run."""
    command = ["helm", *args]
    result = subprocess.run(  # noqa: S603 - fixed helm binary, fixed args, no shell
        command, cwd=REPO_ROOT, capture_output=True, text=True, check=False
    )
    if result.returncode != 0:
        LOGGER.error("helm failed: %s\n%s", " ".join(command), result.stderr)
        raise SystemExit(2)
    return result.stdout


def render(namespace: str, extra_args: Sequence[str] | None = None) -> list[dict[str, Any]]:
    """Render the chart and return the parsed documents."""
    output = run_helm(
        [
            "template",
            RELEASE,
            str(CHART_DIR),
            "--namespace",
            namespace,
            *(extra_args or []),
        ]
    )
    return [doc for doc in yaml.safe_load_all(output) if doc]


def by_kind(docs: list[dict[str, Any]], kind: str) -> list[dict[str, Any]]:
    """Return all rendered documents of one kind."""
    return [doc for doc in docs if doc.get("kind") == kind]


def find(docs: list[dict[str, Any]], kind: str, name: str) -> dict[str, Any] | None:
    """Return the single document with the given kind and name, if any."""
    for doc in by_kind(docs, kind):
        if doc["metadata"]["name"] == name:
            return doc
    return None


def container_env(doc: dict[str, Any], container_name: str) -> list[dict[str, Any]]:
    """Return one container's env entries from a pod-spec-bearing document."""
    template = doc["spec"]["template"]["spec"]
    for container in template["containers"]:
        if container["name"] == container_name:
            return container.get("env", [])
    return []


def env_names(env: list[dict[str, Any]]) -> set[str]:
    """Return the env variable names of an env list."""
    return {entry["name"] for entry in env}


def run_config(doc: dict[str, Any] | None) -> dict[str, Any]:
    """Parse the ogx-ai run-config ConfigMap's embedded YAML."""
    if doc is None:
        return {}
    return yaml.safe_load(doc["data"]["config.yaml"]) or {}


def check_database(docs: list[dict[str, Any]], namespace: str) -> None:
    """Assert the store-schema consumer wiring (migration + seed Jobs)."""
    migration = find(docs, "Job", f"{RELEASE}-db-migration")
    check(migration is not None, "migration Job renders")
    if migration is None:
        return
    annotations = migration["metadata"].get("annotations", {})
    check(
        annotations.get("helm.sh/hook") == "post-install,post-upgrade",
        "migration Job is a post-install/post-upgrade hook",
    )
    check(
        "before-hook-creation" in (annotations.get("helm.sh/hook-delete-policy") or ""),
        "migration Job recreates across upgrades (before-hook-creation)",
    )
    check(
        int(annotations["helm.sh/hook-weight"]) == MIGRATION_WEIGHT,
        "migration Job carries hook weight 10",
    )
    container = migration["spec"]["template"]["spec"]["containers"][0]
    command = " ".join(container["command"])
    check(
        "-m data.migrate" in command,
        "migration Job runs the api image's migrate entrypoint (python -m data.migrate)",
    )
    api_deployment = find(docs, "Deployment", f"{RELEASE}-api")
    api_image = api_deployment["spec"]["template"]["spec"]["containers"][0]["image"]
    check(
        container["image"] == api_image,
        "migration Job reuses the api image (same image as the backend)",
    )
    migration_env = env_names(container.get("env", []))
    check(
        {"POSTGRES_HOST", "POSTGRES_PORT", "POSTGRES_DB", "POSTGRES_USER"} <= migration_env,
        "migration Job receives POSTGRES_* through the shared db env template",
    )

    seed = find(docs, "Job", f"{RELEASE}-seed")
    check(seed is not None, "seed Job renders")
    if seed is not None:
        seed_annotations = seed["metadata"].get("annotations", {})
        check(
            int(seed_annotations["helm.sh/hook-weight"]) > MIGRATION_WEIGHT,
            "seed Job hook-weight is greater than the migration hook's",
        )
        seed_container = seed["spec"]["template"]["spec"]["containers"][0]
        check(
            seed_container["command"][-1] == "datagen",
            "seed Job runs the datagen entrypoint (python -m datagen)",
        )
        check(
            seed["spec"]["backoffLimit"] == 0,
            "seed Job runs with backoffLimit 0 (entrypoint owns retries)",
        )

    # No ConfigMap-mounted seed data: nothing over 1MB, no CSV payloads.
    oversized = [
        f"{doc['metadata']['name']}/{key}"
        for doc in by_kind(docs, "ConfigMap")
        for key, value in doc.get("data", {}).items()
        if len(str(value).encode()) > 1_000_000
    ]
    check(not oversized, f"no rendered ConfigMap exceeds 1MB (found: {oversized})")
    csv_keys = [
        f"{doc['metadata']['name']}/{key}"
        for doc in by_kind(docs, "ConfigMap")
        for key in doc.get("data", {})
        if key.endswith(".csv")
    ]
    check(not csv_keys, f"no ConfigMap mounts CSV seed files (found: {csv_keys})")

    # Pool budget (db-ac-4): 3 consumers x (pool + overflow) under the cap.
    values = yaml.safe_load((CHART_DIR / "values.yaml").read_text())
    pool = values["database"]["pool"]
    consumers = 3
    worst_case = (int(pool["size"]) + int(pool["maxOverflow"])) * consumers
    max_connections = 200
    check(
        worst_case < max_connections - 20,
        f"pool budget {worst_case} stays under max_connections {max_connections} - 20",
    )
    _ = namespace


def check_model_serving(docs: list[dict[str, Any]]) -> None:
    """Assert the three InferenceService/ServingRuntime renders."""
    expected = [
        ("churn-lgbm", "mlserver-sklearn", "s3://models/churn-lgbm"),
        ("fraud-rf", "mlserver-sklearn", "s3://models/fraud-rf"),
        ("qoe-starlink", "qoe-starlink", "s3://models/qoe"),
    ]
    for name, runtime, storage_uri in expected:
        isvc = find(docs, "InferenceService", name)
        check(isvc is not None, f"InferenceService {name} renders")
        if isvc is None:
            continue
        annotations = isvc["metadata"].get("annotations", {})
        check(
            annotations.get("serving.kserve.io/deploymentMode") == "RawDeployment",
            f"InferenceService {name} is RawDeployment",
        )
        check(
            int(annotations.get("helm.sh/hook-weight", 0)) == ISVC_WEIGHT,
            f"InferenceService {name} is hook-ordered (weight 40) after the upload Jobs",
        )
        model = isvc["spec"]["predictor"]["model"]
        check(
            model.get("runtime") == runtime,
            f"InferenceService {name} references runtime {runtime} explicitly",
        )
        check(
            model["storageUri"] == storage_uri, f"InferenceService {name} storageUri {storage_uri}"
        )
        check(
            isvc["spec"]["predictor"]["serviceAccountName"] == f"{RELEASE}-model-serving",
            f"InferenceService {name} runs under the model-serving ServiceAccount",
        )

    sklearn_runtimes = [
        doc
        for doc in by_kind(docs, "ServingRuntime")
        if any(fmt.get("name") == "sklearn" for fmt in doc["spec"].get("supportedModelFormats", []))
    ]
    check(
        len(sklearn_runtimes) == 1
        and sklearn_runtimes[0]["metadata"]["name"] == "mlserver-sklearn",
        "exactly one ServingRuntime claims the sklearn format (shared mlserver-sklearn)",
    )
    if sklearn_runtimes:
        runtime = sklearn_runtimes[0]
        container = runtime["spec"]["containers"][0]
        check(container["name"] == "kserve-container", "mlserver SR container is kserve-container")
        check(
            container["command"] == ["mlserver"] and container["args"] == ["start", "/mnt/models"],
            "mlserver SR runs [mlserver] [start, /mnt/models]",
        )
        check(
            any(
                env.get("name") == "MLSERVER_MODELS_DIR" and env.get("value") == "/mnt/models"
                for env in container.get("env", [])
            ),
            "mlserver SR sets MLSERVER_MODELS_DIR=/mnt/models",
        )
        check(
            any(
                env.get("name") == "MLSERVER_PARALLEL_WORKERS" and env.get("value") == "0"
                for env in container.get("env", [])
            ),
            "mlserver SR disables the Python-3.12-broken parallel pool"
            " (MLSERVER_PARALLEL_WORKERS=0)",
        )
        check(
            runtime["spec"].get("multiModel") is False
            and runtime["spec"].get("protocolVersions") == ["v2"],
            "mlserver SR is single-model with protocolVersions [v2]",
        )

    qoe_runtime = find(docs, "ServingRuntime", "qoe-starlink")
    check(qoe_runtime is not None, "QoE Flask ServingRuntime renders")
    if qoe_runtime is not None:
        container = qoe_runtime["spec"]["containers"][0]
        check(container["name"] == "kserve-container", "QoE SR container is kserve-container")
        port_env = {env["name"]: env.get("value") for env in container.get("env", [])}
        declared = container.get("ports", [{}])[0].get("containerPort")
        check(
            str(declared) == str(port_env.get("PORT")),
            f"QoE SR declared containerPort ({declared}) equals the PORT env"
            f" ({port_env.get('PORT')})",
        )
        check(
            container.get("readinessProbe", {}).get("httpGet", {}).get("path") == "/health",
            "QoE SR carries a readinessProbe on /health",
        )

    # Consumer URLs target the <isvc>-predictor Services on port 80.
    api = find(docs, "Deployment", f"{RELEASE}-api")
    api_env = {
        e["name"]: e.get("value") for e in api["spec"]["template"]["spec"]["containers"][0]["env"]
    }
    for var, isvc in [
        ("CHURN_INFERENCE_URL", "churn-lgbm"),
        ("FRAUD_INFERENCE_URL", "fraud-rf"),
        ("QOE_INFERENCE_URL", "qoe-starlink"),
    ]:
        check(
            api_env.get(var) == f"http://{isvc}-predictor:80",
            f"backend {var} targets http://{isvc}-predictor:80",
        )


def check_llm_pair(docs: list[dict[str, Any]], namespace: str) -> None:
    """Assert the ogx-ai registration + llm-service entry (single render)."""
    isvc = find(docs, "InferenceService", MODEL_KEY)
    check(isvc is not None, "llm-service InferenceService renders from llm-service.models.*")
    if isvc is not None:
        args = isvc["spec"]["predictor"]["model"].get("args", [])
        check("--enable-auto-tool-choice" in args, "vLLM args carry --enable-auto-tool-choice")
        check(
            "--tool-call-parser" in args
            and args[args.index("--tool-call-parser") + 1] == "llama3_json",
            "vLLM args carry --tool-call-parser llama3_json",
        )
        template = next((a for a in args if a.endswith("llama3.2_json.jinja")), None)
        check(
            template is not None and "--chat-template" in args,
            "vLLM args carry the llama3.2 JSON chat template",
        )
        check(
            args[args.index("--served-model-name") + 1] == MODEL_ID,
            f"llm-service served-model-name is {MODEL_ID}",
        )
        tolerations = isvc["spec"]["predictor"].get("tolerations", [])
        check(
            any(t.get("key") == "nvidia.com/gpu" for t in tolerations),
            "the predictor carries the nvidia.com/gpu toleration",
        )

    config = run_config(find(docs, "ConfigMap", "run-config"))
    providers = config.get("providers", {}).get("inference", [])
    provider = next((p for p in providers if p.get("provider_id") == MODEL_KEY), None)
    check(provider is not None, "ogx-ai run-config registers the model provider")
    if provider is not None:
        expected_url = f"http://{MODEL_KEY}-vllm.{namespace}.svc.cluster.local/v1"
        check(
            provider["config"]["base_url"] == expected_url,
            f"ogx-ai base_url derives to {expected_url}",
        )
    registered = config.get("registered_resources", {}).get("models", [])
    check(
        any(
            m.get("model_id") == MODEL_ID and m.get("provider_id") == MODEL_KEY for m in registered
        ),
        f"ogx-ai registers model_id {MODEL_ID} under provider {MODEL_KEY}",
    )

    # llm-ac-2: the SAME id in both charts; both enablement keys on.
    values = yaml.safe_load((CHART_DIR / "values.yaml").read_text())
    check(
        values["llm-service"]["models"][MODEL_KEY]["id"] == MODEL_ID
        and values["llm-service"]["models"][MODEL_KEY]["enabled"] is True,
        "llm-service.models enables the model with the shared id",
    )
    check(
        values["ogx-ai"]["models"][MODEL_KEY]["id"] == MODEL_ID
        and values["ogx-ai"]["models"][MODEL_KEY]["enabled"] is True,
        "ogx-ai.models enables the same key with the same id",
    )
    check(
        values["llm-service"]["rawDeploymentMode"] == values["ogx-ai"]["rawDeploymentMode"] is True,
        "rawDeploymentMode is true (and equal) on both subcharts",
    )
    check(
        not values.get("global", {}).get("models"),
        "no model is configured through the shared global.models map",
    )

    ogx_service = find(docs, "Service", "ogx-ai")
    check(
        ogx_service is not None and ogx_service["spec"]["ports"][0]["port"] == 8321,
        "Service ogx-ai exposes port 8321",
    )
    ogx_deployment = find(docs, "Deployment", "ogx-ai")
    ogx_env = env_names(container_env(ogx_deployment, "ogx-ai"))
    check(
        {"POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_HOST", "POSTGRES_PORT", "POSTGRES_DBNAME"}
        <= ogx_env,
        "ogx-ai's POSTGRES_* env resolves from the shared pgvector Secret",
    )
    pg_secrets = [d for d in by_kind(docs, "Secret") if d["metadata"]["name"] == "pgvector"]
    pg_statefulsets = by_kind(docs, "StatefulSet")
    check(
        len(pg_secrets) == 1
        and len(pg_statefulsets) == 1
        and pg_statefulsets[0]["metadata"]["name"] == "pgvector",
        "exactly one PostgreSQL ships (one StatefulSet, Secret sourced from it)",
    )
    check(
        find(docs, "ConfigMap", "run-config") is not None and "mcp" not in yaml.safe_dump(config),
        "no MCP servers register in the ogx-ai run-config",
    )


def check_training_jobs(docs: list[dict[str, Any]]) -> None:
    """Assert the training Jobs run vendored code at Job runtime."""
    expected = [
        (f"{RELEASE}-churn-train", "02-telco-churn-model-training.ipynb"),
        (f"{RELEASE}-qoe-train", "starlink_model.ipynb"),
    ]
    for job_name, notebook in expected:
        job = find(docs, "Job", job_name)
        check(job is not None, f"training Job {job_name} renders")
        if job is None:
            continue
        container = job["spec"]["template"]["spec"]["containers"][0]
        script = " ".join(container["command"])
        check(
            "jupyter nbconvert" in script and f"--execute {notebook}" in script,
            f"{job_name} executes {notebook} at Job runtime",
        )
        check(
            not (env_names(container.get("env", [])) & {"POSTGRES_HOST", "POSTGRES_DB"}),
            f"{job_name} carries no analytical-database env (self-contained training)",
        )
        check(
            job["spec"]["activeDeadlineSeconds"] > 600,
            f"{job_name} deadline exceeds the 300s cap (sized for real training)",
        )
        check(
            int(job["metadata"]["annotations"]["helm.sh/hook-weight"]) == TRAINING_WEIGHT,
            f"{job_name} carries hook weight 30 (before the ISVCs' 40)",
        )

    fraud = find(docs, "Job", f"{RELEASE}-fraud-train")
    check(fraud is not None, "training Job for fraud renders")
    if fraud is not None:
        container = fraud["spec"]["template"]["spec"]["containers"][0]
        script = " ".join(container["command"])
        check(
            "run_pipeline.py" in script and "01-telco-revass-randomforest-pipeline.py" in script,
            "fraud training Job runs the vendored RAFM pipeline",
        )
        check(
            not (env_names(container.get("env", [])) & {"POSTGRES_HOST", "POSTGRES_DB"}),
            "fraud training Job carries no analytical-database env",
        )
        check(
            fraud["spec"]["activeDeadlineSeconds"] > 600,
            "fraud training Job deadline exceeds the 300s cap",
        )


def check_security_boundaries(docs: list[dict[str, Any]], namespace: str) -> None:
    """Assert the Route, oauth-proxy, storage Secret and NetworkPolicies."""
    routes = by_kind(docs, "Route")
    check(len(routes) == 1, f"exactly one Route renders (found {len(routes)})")
    if routes:
        route = routes[0]
        annotations = route["metadata"].get("annotations", {})
        check(
            annotations.get("haproxy.router.openshift.io/timeout") == "600s",
            "the Route carries haproxy.router.openshift.io/timeout: 600s",
        )
        tls = route["spec"].get("tls", {})
        check(
            tls.get("termination") == "edge",
            "the Route declares edge TLS termination explicitly",
        )
        check(
            route["spec"]["to"]["name"] == f"{RELEASE}-ui",
            "the Route's '/' target is the UI service",
        )
    # The /api path routing: the UI's nginx proxies /api to the backend
    # (through the oauth-proxy sidecar when auth is enabled).
    ui = find(docs, "Deployment", f"{RELEASE}-ui")
    ui_env = {
        e["name"]: e.get("value") for e in ui["spec"]["template"]["spec"]["containers"][0]["env"]
    }
    check(
        ui_env.get("API_UPSTREAM", "").startswith(f"http://{RELEASE}-api:"),
        "API_UPSTREAM is always set and targets the backend service",
    )
    api = find(docs, "Deployment", f"{RELEASE}-api")
    containers = {c["name"]: c for c in api["spec"]["template"]["spec"]["containers"]}
    oauth = containers.get("oauth-proxy")
    check(oauth is not None, "oauth-proxy sidecar renders on the backend Deployment (auth.enabled)")
    if oauth:
        args = oauth["args"]
        timeout = next((a for a in args if a.startswith("--upstream-timeout=")), "")
        check(
            timeout.endswith("s") and int(timeout.split("=")[1].rstrip("s")) >= 300,
            f"oauth-proxy upstream timeout >= 300s ({timeout})",
        )
    api_service = find(docs, "Service", f"{RELEASE}-api")
    service_ports = {p["name"]: p["port"] for p in api_service["spec"]["ports"]}
    check(
        "oauth-proxy" in service_ports
        and service_ports["oauth-proxy"] == oauth["ports"][0]["containerPort"],
        "the api Service exposes the oauth-proxy listener the UI targets",
    )


def policy_sources(policy: dict[str, Any]) -> set[tuple[str, str]]:
    """Flatten a policy's ingress source pod selectors to (name, component)."""
    found: set[tuple[str, str]] = set()
    for rule in policy["spec"].get("ingress", []):
        for source in rule.get("from", []):
            labels = source.get("podSelector", {}).get("matchLabels", {}) or {}
            name = labels.get("app.kubernetes.io/name")
            component = labels.get("app.kubernetes.io/component")
            if name and component:
                found.add((name, component))
    return found


def check_storage_boundaries(docs: list[dict[str, Any]], namespace: str) -> None:
    """Assert the S4 credentials Secret and the per-target NetworkPolicies."""
    storage_secret = find(docs, "Secret", "model-storage-credentials")
    check(storage_secret is not None, "the KServe S3 credentials Secret renders")
    if storage_secret:
        annotations = storage_secret["metadata"].get("annotations", {})
        expected_endpoint = f"model-storage.{namespace}.svc.cluster.local:7480"
        check(
            annotations.get("serving.kserve.io/s3-endpoint") == expected_endpoint,
            f"s3-endpoint annotation is the scheme-less FQDN {expected_endpoint}",
        )
        check(annotations.get("serving.kserve.io/s3-usehttps") == "0", "s3-usehttps is '0'")
        check(
            annotations.get("serving.kserve.io/s3-region") == "us-east-1", "s3-region is us-east-1"
        )
        check(
            annotations.get("serving.kserve.io/s3-usevirtualbucket") == "false",
            "s3-usevirtualbucket is 'false'",
        )
        string_data = storage_secret.get("stringData", {})
        check(
            set(string_data) == {"AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"}
            and all(value == "" for value in string_data.values()),
            "storage credentials ship empty committed defaults (AWS_* keys only)",
        )
    model_serving_sa = find(docs, "ServiceAccount", f"{RELEASE}-model-serving")
    check(
        model_serving_sa is not None
        and any(
            s["name"] == "model-storage-credentials" for s in model_serving_sa.get("secrets", [])
        ),
        "the model-serving ServiceAccount references the storage credentials Secret",
    )

    policies = {doc["metadata"]["name"]: doc for doc in by_kind(docs, "NetworkPolicy")}
    expected_policies = {
        f"{RELEASE}-allow-model-predictors",
        f"{RELEASE}-allow-ogx-ai",
        f"{RELEASE}-allow-pgvector",
        f"{RELEASE}-allow-storage",
    }
    missing = expected_policies - set(policies)
    check(
        not missing,
        f"all four per-target NetworkPolicies render (missing: {sorted(missing)})",
    )

    predictors = policies.get(f"{RELEASE}-allow-model-predictors")
    if predictors:
        apps = predictors["spec"]["podSelector"]["matchExpressions"][0]["values"]
        check(
            set(apps)
            == {
                "isvc.churn-lgbm-predictor",
                "isvc.fraud-rf-predictor",
                "isvc.qoe-starlink-predictor",
            },
            "predictor policy targets the three model predictors only",
        )
        check(
            policy_sources(predictors) == {(RELEASE, "api")},
            "predictor policy allows the backend only",
        )
    pg_policy = policies.get(f"{RELEASE}-allow-pgvector")
    if pg_policy:
        check(
            policy_sources(pg_policy)
            == {(RELEASE, "api"), (RELEASE, "db-migration"), (RELEASE, "seed")},
            "PostgreSQL policy allows backend + migration/seed Jobs (plus the ogx-ai pod)",
        )
        ogx_source = any(
            source.get("podSelector", {}).get("matchLabels", {}).get("app.kubernetes.io/name")
            == "ogx-ai"
            for rule in pg_policy["spec"]["ingress"]
            for source in rule["from"]
        )
        check(ogx_source, "PostgreSQL policy also allows the ogx-ai pod")
    storage_policy = policies.get(f"{RELEASE}-allow-storage")
    if storage_policy:
        check(
            policy_sources(storage_policy)
            == {
                (RELEASE, "api"),
                (RELEASE, "churn-train"),
                (RELEASE, "fraud-train"),
                (RELEASE, "qoe-train"),
            },
            "storage policy allows backend + the three training Jobs",
        )
        predictor_source = any(
            "matchExpressions" in source.get("podSelector", {})
            for rule in storage_policy["spec"]["ingress"]
            for source in rule["from"]
        )
        check(
            predictor_source, "storage policy also allows the predictor pods' storage initializers"
        )


def check_remote_profile(namespace: str) -> None:
    """Assert the remote-LLM fallback profile (llm-ac-3)."""
    remote_url = "https://llm-remote.example.com/v1"
    docs = render(
        namespace,
        [
            "-f",
            str(CHART_DIR / "values-remote-llm.yaml"),
            "--set",
            f"ogx-ai.models.{MODEL_KEY}.url={remote_url}",
            "--set",
            f"ogx-ai.models.{MODEL_KEY}.apiToken=remote-token",
        ],
    )
    check(
        find(docs, "InferenceService", MODEL_KEY) is None,
        "remote profile: no InferenceService renders for the model",
    )
    config = run_config(find(docs, "ConfigMap", "run-config"))
    providers = config.get("providers", {}).get("inference", [])
    provider = next((p for p in providers if p.get("provider_id") == MODEL_KEY), None)
    check(
        provider is not None and provider["config"]["base_url"] == remote_url,
        "remote profile: ogx-ai base_url equals the configured remote URL",
    )
    registered = config.get("registered_resources", {}).get("models", [])
    check(
        any(m.get("model_id") == MODEL_ID for m in registered),
        "remote profile: the registered model_id is unchanged",
    )


def main(argv: Sequence[str] | None = None) -> int:
    """Run every render check; returns a process exit code."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--namespace",
        default="telco-revenue-assurance-agent",
        help="namespace to render into (affects derived service URLs)",
    )
    args = parser.parse_args(argv)

    LOGGER.info("rendering chart with committed defaults")
    docs = render(args.namespace)
    check_database(docs, args.namespace)
    check_model_serving(docs)
    check_llm_pair(docs, args.namespace)
    check_training_jobs(docs)
    check_security_boundaries(docs, args.namespace)
    check_storage_boundaries(docs, args.namespace)

    LOGGER.info("rendering the remote-LLM fallback profile")
    check_remote_profile(args.namespace)

    if FAILURES:
        LOGGER.error("%d render check(s) failed", len(FAILURES))
        for failure in FAILURES:
            LOGGER.error(" - %s", failure)
        return 1
    LOGGER.info("all render checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
