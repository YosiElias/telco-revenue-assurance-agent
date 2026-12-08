"""On-cluster runner for the vendored RAFM RandomForest pipeline.

Executes the Telco-AIX revenue-assurance pipeline
(``01-telco-revass-randomforest-pipeline.py``) **as-is** inside the fraud
training Job. The pipeline is written as Kubeflow Pipelines component
functions; this runner invokes each component's original function (``.python_func``)
in the pipeline's own order — ``data_prep`` -> ``train_model`` ->
``evaluate_model`` -> ``validate_model`` — using a path shim that stands in
for the artifact plumbing Kubeflow would normally provide. No training code is
modified, re-implemented, or regenerated.

Dataset: the pipeline's ``data_prep`` reads ``data/telecom_revass_data.csv.xz``
relative to the working directory. The Job stages the identical file there by
downloading it from the ``fenar/revenue_assurance`` HuggingFace dataset with
bounded retry — never from this quickstart's PostgreSQL analytical store.

The trained artifact lands at ``--model-output`` as the experiment's
``(model, feature_names)`` pickle, ready for ``publish.py``.
"""

from __future__ import annotations

import argparse
import importlib.util
import logging
import shutil
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
LOGGER = logging.getLogger("fraud-pipeline")

#: Bounded retry for the HuggingFace download (4 attempts, exponential
#: backoff 2s/4s/8s capped at 30s): a transient 429/503 must not kill the Job
#: when backoffLimit is 0.
HF_RETRY_ATTEMPTS = 4
HF_RETRY_BASE_DELAY_SECONDS = 2.0
HF_RETRY_MAX_DELAY_SECONDS = 30.0

DEFAULT_DATASET_ID = "fenar/revenue_assurance"
DEFAULT_DATASET_FILE = "telecom_revass_data.csv.xz"


class PipelineError(RuntimeError):
    """A training-pipeline failure; the Job exits non-zero when this escapes."""


@dataclass
class ArtifactPath:
    """Stand-in for a KFP artifact: the components only touch ``.path``."""

    path: str


def load_pipeline_module(path: Path) -> ModuleType:
    """Import the vendored pipeline script as a module (never as ``__main__``)."""
    spec = importlib.util.spec_from_file_location("telco_aix_rafm_pipeline", path)
    if spec is None or spec.loader is None:
        raise PipelineError(f"cannot import pipeline module from {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def fetch_dataset(dataset_id: str, filename: str, destination: Path) -> None:
    """Download the RAFM dataset file from HuggingFace with bounded retry."""
    from huggingface_hub import hf_hub_download

    last_error: Exception | None = None
    for attempt in range(1, HF_RETRY_ATTEMPTS + 1):
        try:
            local = Path(
                hf_hub_download(repo_id=dataset_id, filename=filename, repo_type="dataset")
            )
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(local, destination)
            LOGGER.info(
                "staged %s from %s (%d bytes) at %s",
                filename,
                dataset_id,
                destination.stat().st_size,
                destination,
            )
            return
        except Exception as error:  # any hub/network error here means "retry"
            last_error = error
            if attempt == HF_RETRY_ATTEMPTS:
                break
            delay = min(
                HF_RETRY_BASE_DELAY_SECONDS * 2 ** (attempt - 1), HF_RETRY_MAX_DELAY_SECONDS
            )
            LOGGER.warning(
                "dataset download attempt %d failed: %s (retrying in %ss)",
                attempt,
                error,
                delay,
            )
            time.sleep(delay)
    raise PipelineError(
        f"HuggingFace download of {dataset_id}/{filename} failed after {HF_RETRY_ATTEMPTS} attempts"
    ) from last_error


def run_pipeline(module: ModuleType, workdir: Path, artifacts: Path, model_output: Path) -> Path:
    """Run the four pipeline components in order; return the model artifact path.

    Each component executes its original function body against the staged
    dataset; the artifact shims carry the file paths between steps exactly as
    the Kubeflow graph would.
    """
    data_prep = module.data_prep.python_func
    train_model = module.train_model.python_func
    evaluate_model = module.evaluate_model.python_func
    validate_model = module.validate_model.python_func

    x_train = ArtifactPath(str(artifacts / "x_train.pkl"))
    x_test = ArtifactPath(str(artifacts / "x_test.pkl"))
    y_train = ArtifactPath(str(artifacts / "y_train.pkl"))
    y_test = ArtifactPath(str(artifacts / "y_test.pkl"))
    LOGGER.info(
        "running component data_prep (reads %s)",
        workdir / "data" / "telecom_revass_data.csv.xz",
    )
    data_prep(x_train_file=x_train, x_test_file=x_test, y_train_file=y_train, y_test_file=y_test)

    model = ArtifactPath(str(model_output))
    LOGGER.info("running component train_model")
    train_model(x_train_file=x_train, y_train_file=y_train, model_file=model)

    metrics = ArtifactPath(str(artifacts / "mlpipeline_metrics.json"))
    LOGGER.info("running component evaluate_model")
    evaluate_model(
        x_test_file=x_test, y_test_file=y_test, model_file=model, mlpipeline_metrics_file=metrics
    )

    LOGGER.info("running component validate_model")
    validate_model(model_file=model)

    if not Path(model.path).is_file():
        raise PipelineError(f"pipeline produced no model artifact at {model.path}")
    LOGGER.info("pipeline complete; model artifact at %s", model.path)
    return Path(model.path)


def main(argv: list[str] | None = None) -> int:
    """Run the vendored pipeline; returns a process exit code."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--pipeline",
        type=Path,
        default=Path("/opt/telco-aix/revenueassurance/01-telco-revass-randomforest-pipeline.py"),
        help="vendored RAFM pipeline script",
    )
    parser.add_argument("--dataset-id", default=DEFAULT_DATASET_ID, help="HuggingFace dataset id")
    parser.add_argument(
        "--dataset-file", default=DEFAULT_DATASET_FILE, help="dataset file inside the repo"
    )
    parser.add_argument(
        "--model-output",
        type=Path,
        default=Path("artifacts/fraud-rf.pkl"),
        help="where the trained (model, feature_names) pickle lands",
    )
    parser.add_argument(
        "--workdir", type=Path, default=Path.cwd(), help="directory the pipeline reads data/ from"
    )
    args = parser.parse_args(argv)

    artifacts = args.model_output.parent
    artifacts.mkdir(parents=True, exist_ok=True)
    fetch_dataset(args.dataset_id, args.dataset_file, args.workdir / "data" / args.dataset_file)
    module = load_pipeline_module(args.pipeline)
    run_pipeline(module, args.workdir, artifacts, args.model_output)
    LOGGER.info("model artifact ready at %s", args.model_output)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except PipelineError as error:
        LOGGER.error("pipeline failed: %s", error)
        sys.exit(1)
