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
