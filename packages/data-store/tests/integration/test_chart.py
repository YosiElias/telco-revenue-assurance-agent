from __future__ import annotations

import base64
import subprocess
from pathlib import Path

import yaml

REPOSITORY_ROOT = Path(__file__).resolve().parents[4]
CHART_DIR = REPOSITORY_ROOT / "chart"


def run_helm(*arguments: str) -> str:
    return subprocess.run(
        ["helm", *arguments],
        check=True,
        capture_output=True,
        text=True,
        cwd=REPOSITORY_ROOT,
    ).stdout


def test_chart_renders_pinned_pgvector_and_schema_aware_seed_job() -> None:
    if not any(CHART_DIR.glob("charts/*.tgz")):
        run_helm("dependency", "build", str(CHART_DIR))
    rendered = run_helm("template", "telco", str(CHART_DIR), "--namespace", "telco-agent")
    documents = [document for document in yaml.safe_load_all(rendered) if document]
    by_kind_name = {
        (document["kind"], document["metadata"]["name"]): document for document in documents
    }

    secret = by_kind_name[("Secret", "telco-pgvector")]
    service = by_kind_name[("Service", "telco-pgvector")]
    statefulset = by_kind_name[("StatefulSet", "telco-pgvector")]
    job = by_kind_name[("Job", "telco-telco-seed")]

    assert statefulset["spec"]["template"]["spec"]["containers"][0]["image"] == (
        "docker.io/pgvector/pgvector:pg17"
    )
    assert service["spec"]["ports"][0]["port"] == 5432
    assert base64.b64decode(secret["data"]["host"]) == b"telco-pgvector"
    assert base64.b64decode(secret["data"]["dbname"]) == b"telco"

    assert job["metadata"]["annotations"]["helm.sh/hook"] == "post-install,post-upgrade"
    init_container = job["spec"]["template"]["spec"]["initContainers"][0]
    seed_container = job["spec"]["template"]["spec"]["containers"][0]
    assert init_container["image"] == seed_container["image"]
    assert "telco-migrate" in init_container["args"][0]
    assert "telco-seed" in seed_container["args"][0]
    assert "--profile full" in seed_container["args"][0]
    for container in (init_container, seed_container):
        env = {item["name"]: item for item in container["env"]}
        for name in ("POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_HOST", "POSTGRES_PORT"):
            assert env[name]["valueFrom"]["secretKeyRef"] == {
                "name": "telco-pgvector",
                "key": name.removeprefix("POSTGRES_").lower().replace("host", "host"),
            }
        assert env["POSTGRES_DBNAME"]["valueFrom"]["secretKeyRef"] == {
            "name": "telco-pgvector",
            "key": "dbname",
        }


def test_chart_lints() -> None:
    run_helm("lint", str(CHART_DIR))


def test_chart_renders_authenticated_app_topology() -> None:
    rendered = run_helm("template", "telco", str(CHART_DIR), "--namespace", "telco-agent")
    documents = [document for document in yaml.safe_load_all(rendered) if document]
    by_kind_name = {
        (document["kind"], document["metadata"]["name"]): document for document in documents
    }

    route = by_kind_name[("Route", "telco-telco-ui")]
    frontend_service = by_kind_name[("Service", "telco-telco-ui")]
    backend_service = by_kind_name[("Service", "telco-telco-api")]
    frontend = by_kind_name[("Deployment", "telco-telco-ui")]
    backend = by_kind_name[("Deployment", "telco-telco-api")]
    auth_secret = by_kind_name[("Secret", "telco-telco-auth")]
    service_account = by_kind_name[("ServiceAccount", "telco-telco-auth")]
    token_review = by_kind_name[
        ("ClusterRoleBinding", "telco-telco-auth-tokenreview")
    ]
    api_network_policy = by_kind_name[("NetworkPolicy", "telco-telco-api")]

    assert route["spec"]["to"]["name"] == frontend_service["metadata"]["name"]
    assert route["spec"]["port"]["targetPort"] == "http"
    assert frontend_service["spec"]["ports"][0]["targetPort"] == "oauth-proxy"
    assert backend_service["spec"]["ports"][0]["port"] == 8000

    frontend_container = frontend["spec"]["template"]["spec"]["containers"][0]
    assert frontend_container["image"] == "quay.io/example/telco-ui:latest"
    assert frontend_container["ports"][0]["containerPort"] == 8080
    assert frontend_container["env"][0]["value"] == "telco-telco-api:8000"

    assert frontend["spec"]["template"]["spec"]["serviceAccountName"] == (
        service_account["metadata"]["name"]
    )
    assert token_review["roleRef"]["name"] == "system:auth-delegator"
    assert token_review["subjects"][0]["namespace"] == "telco-agent"
    assert api_network_policy["spec"]["ingress"][0]["from"][0]["podSelector"][
        "matchLabels"
    ]["app.kubernetes.io/component"] == "frontend"

    oauth_proxy = frontend["spec"]["template"]["spec"]["containers"][1]
    assert oauth_proxy["name"] == "oauth-proxy"
    assert oauth_proxy["image"] == "quay.io/openshift/origin-oauth-proxy:latest"
    assert oauth_proxy["args"] == [
        "--provider=openshift",
        "--http-address=0.0.0.0:4180",
        "--https-address=",
        "--openshift-service-account=telco-telco-auth",
        "--upstream=http://127.0.0.1:8080",
        "--cookie-secret=$(OAUTH_COOKIE_SECRET)",
        "--cookie-secure=false",
        "--pass-user-bearer-token=true",
        "--scope=user:info user:check-access",
    ]
    assert oauth_proxy["env"][0]["valueFrom"]["secretKeyRef"] == {
        "name": auth_secret["metadata"]["name"],
        "key": "cookie-secret",
    }
    assert oauth_proxy["ports"][0]["containerPort"] == 4180

    backend_container = backend["spec"]["template"]["spec"]["containers"][0]
    assert backend_container["image"] == "quay.io/example/telco-api:latest"
    assert backend_container["ports"][0]["containerPort"] == 8000
    env = {item["name"]: item for item in backend_container["env"]}
    assert env["TELCO_TRUST_OAUTH_PROXY"]["value"] == "true"
    assert env["TELCO_DATABASE_URL"]["value"].startswith("postgresql+asyncpg://$(POSTGRES_USER)")
    assert env["POSTGRES_PASSWORD"]["valueFrom"]["secretKeyRef"]["name"] == "telco-pgvector"
    assert backend_container["envFrom"][0]["configMapRef"]["name"] == "telco-telco-prediction"


def test_chart_renders_scoped_churn_kserve_service() -> None:
    rendered = run_helm("template", "telco", str(CHART_DIR), "--namespace", "telco-agent")
    documents = [document for document in yaml.safe_load_all(rendered) if document]
    by_kind_name = {
        (document["kind"], document["metadata"]["name"]): document for document in documents
    }

    service = by_kind_name[("InferenceService", "telco-telco-churn")]
    service_account = by_kind_name[("ServiceAccount", "telco-churn-model")]
    network_policy = by_kind_name[("NetworkPolicy", "telco-telco-churn")]
    config_map = by_kind_name[("ConfigMap", "telco-telco-prediction")]

    model = service["spec"]["predictor"]["model"]
    assert model["modelFormat"] == {"name": "lightgbm"}
    assert model["runtime"] == "kserve-mlserver"
    assert model["storageUri"] == "s3://telco-models/churn/lightgbm-model.txt"
    assert model["protocolVersion"] == "v2"
    assert service["spec"]["predictor"]["serviceAccountName"] == "telco-churn-model"
    assert service["metadata"]["annotations"]["serving.kserve.io/storage-spec-secret"] == (
        "telco-churn-model-storage"
    )
    assert service_account["metadata"]["labels"]["app.kubernetes.io/component"] == "churn-model"

    egress = network_policy["spec"]["egress"]
    assert egress[0]["to"][0]["namespaceSelector"]["matchLabels"][
        "kubernetes.io/metadata.name"
    ] == "openshift-dns"
    assert egress[1]["to"] == [{"ipBlock": {"cidr": "10.0.0.0/8"}}]

    expected_churn_config = {
        "TELCO_CHURN_MODEL_ID": "telco-churn-lightgbm",
        "TELCO_CHURN_MODEL_VERSION": "1",
        "TELCO_CHURN_ENDPOINT": (
            "http://telco-telco-churn-predictor.telco-agent.svc.cluster.local"
            "/v2/models/telco-telco-churn/infer"
        ),
        "TELCO_CHURN_BATCH_SIZE": "512",
        "TELCO_CHURN_CACHE_MAX_ENTRIES": "1024",
        "TELCO_CHURN_CACHE_TTL_SECONDS": "300",
        "TELCO_CHURN_TIMEOUT_SECONDS": "10",
    }
    assert {key: config_map["data"][key] for key in expected_churn_config} == (
        expected_churn_config
    )


def test_chart_renders_scoped_fraud_kserve_service() -> None:
    rendered = run_helm("template", "telco", str(CHART_DIR), "--namespace", "telco-agent")
    documents = [document for document in yaml.safe_load_all(rendered) if document]
    by_kind_name = {
        (document["kind"], document["metadata"]["name"]): document for document in documents
    }

    service = by_kind_name[("InferenceService", "telco-telco-fraud")]
    service_account = by_kind_name[("ServiceAccount", "telco-fraud-model")]
    network_policy = by_kind_name[("NetworkPolicy", "telco-telco-fraud")]
    config_map = by_kind_name[("ConfigMap", "telco-telco-prediction")]

    model = service["spec"]["predictor"]["model"]
    assert model["modelFormat"] == {"name": "sklearn"}
    assert model["runtime"] == "kserve-mlserver"
    assert model["storageUri"] == "s3://telco-models/fraud/sklearn-model.joblib"
    assert model["protocolVersion"] == "v2"
    assert service["spec"]["predictor"]["serviceAccountName"] == "telco-fraud-model"
    assert service["metadata"]["annotations"]["serving.kserve.io/storage-spec-secret"] == (
        "telco-fraud-model-storage"
    )
    assert service_account["metadata"]["labels"]["app.kubernetes.io/component"] == "fraud-model"

    egress = network_policy["spec"]["egress"]
    assert egress[0]["to"][0]["namespaceSelector"]["matchLabels"][
        "kubernetes.io/metadata.name"
    ] == "openshift-dns"
    assert egress[1]["to"] == [{"ipBlock": {"cidr": "10.0.0.0/8"}}]

    assert config_map["data"] == {
        "TELCO_CHURN_MODEL_ID": "telco-churn-lightgbm",
        "TELCO_CHURN_MODEL_VERSION": "1",
        "TELCO_CHURN_ENDPOINT": (
            "http://telco-telco-churn-predictor.telco-agent.svc.cluster.local"
            "/v2/models/telco-telco-churn/infer"
        ),
        "TELCO_CHURN_BATCH_SIZE": "512",
        "TELCO_CHURN_CACHE_MAX_ENTRIES": "1024",
        "TELCO_CHURN_CACHE_TTL_SECONDS": "300",
        "TELCO_CHURN_TIMEOUT_SECONDS": "10",
        "TELCO_FRAUD_MODEL_ID": "telco-fraud-sklearn",
        "TELCO_FRAUD_MODEL_VERSION": "1",
        "TELCO_FRAUD_ENDPOINT": (
            "http://telco-telco-fraud-predictor.telco-agent.svc.cluster.local"
            "/v2/models/telco-telco-fraud/infer"
        ),
        "TELCO_FRAUD_BATCH_SIZE": "1024",
        "TELCO_FRAUD_CACHE_MAX_ENTRIES": "4096",
        "TELCO_FRAUD_CACHE_TTL_SECONDS": "300",
        "TELCO_FRAUD_TIMEOUT_SECONDS": "10",
        "TELCO_QOE_MODEL_ID": "telco-qoe-starlink",
        "TELCO_QOE_MODEL_VERSION": "1",
        "TELCO_QOE_ENDPOINT": (
            "http://telco-telco-qoe-predictor.telco-agent.svc.cluster.local"
            "/v2/models/telco-telco-qoe/infer"
        ),
        "TELCO_QOE_BATCH_SIZE": "1024",
        "TELCO_QOE_CACHE_MAX_ENTRIES": "4096",
        "TELCO_QOE_CACHE_TTL_SECONDS": "300",
        "TELCO_QOE_TIMEOUT_SECONDS": "10",
    }

    fraud_only = run_helm(
        "template",
        "telco",
        str(CHART_DIR),
        "--namespace",
        "telco-agent",
        "--set",
        "churn.enabled=false",
    )
    independent_documents = [
        document for document in yaml.safe_load_all(fraud_only) if document
    ]
    independent_by_kind_name = {
        (document["kind"], document["metadata"]["name"]): document
        for document in independent_documents
    }
    assert ("InferenceService", "telco-telco-churn") not in independent_by_kind_name
    assert independent_by_kind_name[("InferenceService", "telco-telco-fraud")][
        "spec"
    ]["predictor"]["model"]["modelFormat"] == {"name": "sklearn"}
    independent_config = independent_by_kind_name[
        ("ConfigMap", "telco-telco-prediction")
    ]["data"]
    assert not any(key.startswith("TELCO_CHURN_") for key in independent_config)


def test_chart_renders_scoped_qoe_kserve_service() -> None:
    rendered = run_helm("template", "telco", str(CHART_DIR), "--namespace", "telco-agent")
    documents = [document for document in yaml.safe_load_all(rendered) if document]
    by_kind_name = {
        (document["kind"], document["metadata"]["name"]): document for document in documents
    }

    service = by_kind_name[("InferenceService", "telco-telco-qoe")]
    service_account = by_kind_name[("ServiceAccount", "telco-qoe-model")]
    network_policy = by_kind_name[("NetworkPolicy", "telco-telco-qoe")]
    config_map = by_kind_name[("ConfigMap", "telco-telco-prediction")]

    model = service["spec"]["predictor"]["model"]
    assert model["modelFormat"] == {"name": "sklearn"}
    assert model["runtime"] == "kserve-mlserver"
    assert model["storageUri"] == "s3://telco-models/qoe/starlink-model.joblib"
    assert model["protocolVersion"] == "v2"
    assert service["spec"]["predictor"]["serviceAccountName"] == "telco-qoe-model"
    assert service["metadata"]["annotations"]["serving.kserve.io/storage-spec-secret"] == (
        "telco-qoe-model-storage"
    )
    assert service_account["metadata"]["labels"]["app.kubernetes.io/component"] == "qoe-model"

    egress = network_policy["spec"]["egress"]
    assert egress[0]["to"][0]["namespaceSelector"]["matchLabels"][
        "kubernetes.io/metadata.name"
    ] == "openshift-dns"
    assert egress[1]["to"] == [{"ipBlock": {"cidr": "10.0.0.0/8"}}]

    expected_config = {
        "TELCO_QOE_MODEL_ID": "telco-qoe-starlink",
        "TELCO_QOE_MODEL_VERSION": "1",
        "TELCO_QOE_ENDPOINT": (
            "http://telco-telco-qoe-predictor.telco-agent.svc.cluster.local"
            "/v2/models/telco-telco-qoe/infer"
        ),
        "TELCO_QOE_BATCH_SIZE": "1024",
        "TELCO_QOE_CACHE_MAX_ENTRIES": "4096",
        "TELCO_QOE_CACHE_TTL_SECONDS": "300",
        "TELCO_QOE_TIMEOUT_SECONDS": "10",
    }
    assert {key: config_map["data"][key] for key in expected_config} == expected_config

    qoe_only = run_helm(
        "template",
        "telco",
        str(CHART_DIR),
        "--namespace",
        "telco-agent",
        "--set",
        "churn.enabled=false",
        "--set",
        "fraud.enabled=false",
    )
    independent_documents = [
        document for document in yaml.safe_load_all(qoe_only) if document
    ]
    independent_by_kind_name = {
        (document["kind"], document["metadata"]["name"]): document
        for document in independent_documents
    }
    assert ("InferenceService", "telco-telco-churn") not in independent_by_kind_name
    assert ("InferenceService", "telco-telco-fraud") not in independent_by_kind_name
    independent_config = independent_by_kind_name[
        ("ConfigMap", "telco-telco-prediction")
    ]["data"]
    assert not any(key.startswith("TELCO_CHURN_") for key in independent_config)
    assert not any(key.startswith("TELCO_FRAUD_") for key in independent_config)
