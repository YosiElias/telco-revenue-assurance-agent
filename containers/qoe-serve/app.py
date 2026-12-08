"""Starlink QoE Flask server, adapted from the Telco-AIX experiment.

This is the experiment's ``starlink-inference.py`` adapted only where the
OpenShift AI / KServe integration requires it (the vendored original stays
untouched under ``vendor/telco-aix/starlink/``):

- ``PORT`` and ``MODEL_DIR`` come from the environment (KServe's storage
  initializer downloads the trained trio from S4 into ``MODEL_DIR``).
- The model loads eagerly at startup and fails fast (exit non-zero) instead
  of serving 500s from a lazy load that already "succeeded".
- A ``/health`` endpoint backs the ServingRuntime readiness probe, so the
  pod is Ready only when the model is usable.
- Unseen season/weather values (outside the label-encoder vocabulary) return
  a defined 400 payload instead of an unhandled 500.

The forward path is exactly the experiment's: ``batch_first=True`` class
definition, ``X.unsqueeze(1)``, ``torch.mean(dim=1)``, ``model.eval()``,
``torch.no_grad()``. The notebook/server class-definition discrepancy is
deliberately NOT reconciled.
"""

from __future__ import annotations

import json
import logging
import os
import sys
from typing import Any

import joblib
import numpy as np
import torch
from flask import Flask, jsonify, make_response, render_template, request

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
LOGGER = logging.getLogger("qoe-serve")

PORT = int(os.environ.get("PORT", "8080"))
MODEL_DIR = os.environ.get("MODEL_DIR", "/mnt/models")
BASE_DIR = os.getcwd()
DATA_DIR = os.path.join(BASE_DIR, "data")
TEMPLATES_DIR = os.path.join(BASE_DIR, "templates")

app = Flask(__name__)

# CORS configuration (unchanged from the experiment)
try:
    from flask_cors import CORS

    CORS(
        app,
        resources={
            r"/*": {
                "origins": ["*"],
                "methods": ["GET", "POST", "OPTIONS"],
                "allow_headers": ["Content-Type", "Authorization"],
                "expose_headers": ["Content-Type"],
                "max_age": 3600,
            }
        },
    )
except ImportError:  # the experiment treats flask-cors as optional at import
    LOGGER.warning("flask_cors not available; CORS headers disabled")

# Load static data shipped with the image (elevation cache and locations)
try:
    with open(os.path.join(DATA_DIR, "starlink_locations.json")) as locations_file:
        locations_data = json.load(locations_file)
    LOGGER.info("Loaded %d locations", len(locations_data))
    with open(os.path.join(DATA_DIR, "elevation_cache.json")) as elevation_file:
        elevation_cache = json.load(elevation_file)
    LOGGER.info("Loaded elevation cache")
except Exception:  # the experiment degrades to defaults when data files are absent
    locations_data = []
    elevation_cache = {}


class StarlinkTransformer(torch.nn.Module):
    """The experiment's model class (server variant, ``batch_first=True``)."""

    def __init__(
        self,
        input_dim: int,
        num_heads: int = 4,
        dim_feedforward: int = 128,
        dropout: float = 0.1,
    ) -> None:
        """Build the 2-layer transformer encoder + regression head."""
        super().__init__()
        self.transformer = torch.nn.TransformerEncoder(
            torch.nn.TransformerEncoderLayer(
                d_model=input_dim,
                nhead=num_heads,
                dim_feedforward=dim_feedforward,
                dropout=dropout,
                batch_first=True,
            ),
            num_layers=2,
        )
        self.fc = torch.nn.Linear(input_dim, 1)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        """Run the experiment's forward path (mean-pooled encoder -> head)."""
        x = self.transformer(x)
        x = torch.mean(x, dim=1)
        return self.fc(x)


class ModelState:
    """Holder for the eagerly loaded artifact trio (the experiment's globals)."""

    def __init__(self) -> None:
        """Start empty; :func:`load_model` populates or the process exits."""
        self.model: StarlinkTransformer | None = None
        self.scaler: Any = None
        self.label_encoders: Any = None


STATE = ModelState()


def load_model() -> bool:
    """Load the artifact trio from ``MODEL_DIR`` into the serving state."""
    try:
        STATE.model = StarlinkTransformer(input_dim=8)
        state_dict = torch.load(
            os.path.join(MODEL_DIR, "starlink_transformer.pth"),
            map_location=torch.device("cpu"),
        )
        STATE.model.load_state_dict(state_dict)
        STATE.model.eval()
        STATE.scaler = joblib.load(os.path.join(MODEL_DIR, "scaler.joblib"))
        STATE.label_encoders = joblib.load(os.path.join(MODEL_DIR, "label_encoders.joblib"))
    except Exception as error:
        LOGGER.error("model load failed from %s: %s", MODEL_DIR, error)
        return False
    LOGGER.info("model trio loaded from %s", MODEL_DIR)
    return True


@app.route("/")
def home():
    """Serve the experiment's web UI."""
    response = make_response(render_template("index.html"))
    response.headers.add("Access-Control-Allow-Origin", "*")
    return response


@app.route("/health")
def health():
    """Readiness probe target: only reachable once the model is usable."""
    response = make_response(jsonify({"status": "ok", "model_dir": MODEL_DIR}))
    response.headers.add("Access-Control-Allow-Origin", "*")
    return response


@app.route("/locations", methods=["GET", "OPTIONS"])
def get_locations():
    """Return the shipped Starlink location list."""
    if request.method == "OPTIONS":
        return handle_preflight()
    response = make_response(jsonify(locations_data))
    response.headers.add("Access-Control-Allow-Origin", "*")
    return response


@app.route("/elevation/<float:lat>/<float:lon>", methods=["GET", "OPTIONS"])
def get_elevation(lat: float, lon: float):
    """Return the cached elevation for a coordinate (default 100.0)."""
    if request.method == "OPTIONS":
        return handle_preflight()
    key = f"{lat},{lon}"
    elevation = elevation_cache.get(key, 100.0)
    response = make_response(jsonify({"elevation": elevation}))
    response.headers.add("Access-Control-Allow-Origin", "*")
    return response


@app.route("/predict", methods=["POST", "OPTIONS"])
def predict():
    """Predict QoE for one location; the experiment's forward path, unchanged."""
    if request.method == "OPTIONS":
        return handle_preflight()

    try:
        data = request.json
        lat = data["latitude"]
        lon = data["longitude"]
        season = data["season"]
        weather = data["weather"]

        elevation = elevation_cache.get(f"{lat},{lon}", 100.0)

        features = np.array(
            [
                [
                    lat,
                    lon,
                    elevation,
                    15,  # visible_satellites
                    3,  # serving_satellites
                    0.51,  # signal_loss_db
                    STATE.label_encoders["season"].transform([season])[0],
                    STATE.label_encoders["weather"].transform([weather])[0],
                ]
            ]
        )

        features_scaled = STATE.scaler.transform(features)

        with torch.no_grad():
            X = torch.FloatTensor(features_scaled)
            prediction = STATE.model(X.unsqueeze(1))
            qoe = prediction.item()

        response = make_response(
            jsonify(
                {
                    "qoe": round(qoe, 2),
                    "satellites": 15,
                    "download": round(130 * (qoe / 100)),
                    "upload": round(15 * (qoe / 100)),
                    "latency": round(40 + abs(lat) / 90 * 20),
                }
            )
        )
        response.headers.add("Access-Control-Allow-Origin", "*")
        return response

    except ValueError as error:
        # Unseen season/weather values fail LabelEncoder.transform with a
        # ValueError: answer with a defined 4xx payload, not a 500.
        LOGGER.warning("rejected /predict payload: %s", error)
        return (
            jsonify(
                {
                    "error": "unknown season or weather value",
                    "detail": str(error),
                    "vocabulary": {
                        "season": sorted(STATE.label_encoders["season"].classes_.tolist()),
                        "weather": sorted(STATE.label_encoders["weather"].classes_.tolist()),
                    },
                }
            ),
            400,
        )
    except Exception:
        # Log full details server-side only; return a generic message to the
        # client to avoid leaking internals.
        app.logger.exception("Error during inference")
        return jsonify({"error": "Internal Server Error"}), 500


@app.route("/debug/cors", methods=["GET", "OPTIONS"])
def debug_cors():
    """CORS debug endpoint from the experiment (in-cluster, policy-guarded)."""
    if request.method == "OPTIONS":
        return handle_preflight()
    return jsonify(
        {
            "status": "ok",
            "headers": dict(request.headers),
            "origin": request.headers.get("Origin", "none"),
            "method": request.method,
        }
    )


def handle_preflight():
    """Answer a CORS preflight (unchanged from the experiment)."""
    response = make_response()
    response.headers.add("Access-Control-Allow-Origin", "*")
    response.headers.add("Access-Control-Allow-Headers", "Content-Type")
    response.headers.add("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
    response.headers.add("Access-Control-Max-Age", "3600")
    return response


@app.after_request
def after_request(response):
    """Apply the experiment's CORS response headers."""
    response.headers.add("Access-Control-Allow-Origin", "*")
    response.headers.add("Access-Control-Allow-Headers", "Content-Type")
    response.headers.add("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
    return response


if __name__ == "__main__":
    LOGGER.info("Starlink QoE server starting on port %d (model dir %s)", PORT, MODEL_DIR)
    if not load_model():
        LOGGER.error("model trio not loadable from %s — refusing to serve", MODEL_DIR)
        sys.exit(1)
    # A container must listen on every interface; the edge Route and the
    # network policies own exposure.
    app.run(host="0.0.0.0", port=PORT, debug=False)  # noqa: S104
