# Vendored Telco-AIX experiment sources

The three model experiments this quickstart trains on-cluster (churn LightGBM,
revenue-assurance BalancedRandomForest, Starlink QoE transformer) run **as-is**
from this directory. Nothing clones Telco-AIX at run time: this copy is the
pinned, air-gap-friendly source of truth for the training code.

- **Upstream repository:** <https://github.com/open-experiments/Telco-AIX>
- **Pinned ref:** `88e1365329e0a33975052f137ba7d0e59efe36cd` (main HEAD,
  2026-08-12, "Merge pull request #34 from elhadjici/add-python-version")
- **License:** MIT — see [LICENSE](LICENSE). The license text and this
  provenance record are kept at the vendor root.

17 of the 19 vendored files are byte-for-byte copies of the upstream files at
the pinned ref. The two churn files carry a **minimal pandas-3 compatibility
patch** — see [Local patch](#local-patch). No model, feature, or
hyperparameter logic changed anywhere.

## What is vendored

Only the three experiment directories, and within them only the files the
training Jobs need to run (plus each experiment's own documentation):

| Path | Purpose |
|---|---|
| `churn/01-telco-customer-churn-data-generator.py` | Generates the notebook's own ~1M-row training data |
| `churn/02-telco-churn-model-training.ipynb` | Trains `LGBMClassifier` (+ a BRFC baseline) and pickles `(model, feature_names)` |
| `churn/requirements.txt` | The experiment's dependency surface (installed in the churn training image) |
| `churn/ReadMe.md` | Experiment documentation |
| `revenueassurance/01-telco-revass-randomforest-pipeline.py` | The RandomForest (not Transformer) pipeline: Kubeflow component functions the fraud training Job executes directly |
| `revenueassurance/01-randomforest-model_server.py` | The experiment's Flask server — kept only as the reference contract (feature list, reindex semantics, label mapping); serving is KServe, not this file |
| `revenueassurance/requirements.txt`, `revenueassurance/Pipfile` | The experiment's dependency surface |
| `revenueassurance/ReadMe.md` | Experiment documentation |
| `starlink/starlink_model.ipynb` | Trains the Starlink transformer (200 epochs) against `data/starlink_data.csv` |
| `starlink/starlink-inference.py` | The experiment's Flask app — the serving image adapts this (PORT/MODEL_DIR env, eager load, `/health`); the vendored copy stays untouched |
| `starlink/data/starlink_data.csv` | Committed training data (~12MB) the notebook reads |
| `starlink/data/elevation_cache.json`, `starlink/data/starlink_locations.json`, `starlink/static/starlink_locations.json`, `starlink/templates/index.html` | Static data the serving image ships alongside the trained artifacts |
| `starlink/requirements.txt`, `starlink/README.md` | Dependency surface and documentation |

Deliberately **not** vendored: `*/models/` (pre-baked artifacts — this
quickstart serves only freshly trained artifacts from S4), the 62MB
`revenueassurance/data/telecom_revass_data.csv.xz` (the fraud training Job
downloads the identical file from the `fenar/revenue_assurance` HuggingFace
dataset at run time), the experiment Dockerfiles (they execute training at
image build time, which the train-on-cluster contract forbids), the
superseded Flask serving entry point for churn, the Transformer variant of the
revenue-assurance pipeline, `k8s/`/`ocp/`/`pipeline/` deployment manifests, and
screenshot assets.

## Local patch

**User decision at the Phase 6 gate (2026-12-08): "Patch vendored copy"** —
two mechanical pandas-3 compatibility fixes in the churn sources, applied to
the vendored copy. Reason: the upstream churn experiment is pandas-2-era code
that cannot run under its own `requirements.txt` floor (`pandas>=3.0.5`):

1. the notebook's `DataFrame.drop(columns=[...], axis=1)` raises
   `ValueError: Cannot specify both 'axis' and 'index'/'columns'` under every
   pandas satisfying that floor (reproduced against 3.0.5 and 3.1.2 in the
   churn training image);
2. the generator's `groupby("CustomerID", group_keys=False).apply(...)` hits
   the documented pandas 3.0 change that excludes grouping columns from
   `groupby().apply()` results, silently dropping `CustomerID` from the
   generated CSV, after which the notebook fails with
   `KeyError: "['CustomerID'] not found in axis"`.

Both failures were reproduced in-image (reduced scale) before the decision;
with exactly these two fixes the full pipeline runs end to end (data
generation, BRFC + LGBM training, tuple artifact, publish staging, MLServer
V2 `predict_proba`). The spec's churn constraint and `deviations[]` record
this amendment.

Exact changes (nothing else in either file differs from the pinned ref):

`churn/02-telco-churn-model-training.ipynb` (cell "Data Preprocessing"):

```diff
-    "X = data.drop(columns=['CustomerID', 'HasChurned'] + date_columns, axis=1)\n",
+    "X = data.drop(columns=['CustomerID', 'HasChurned'] + date_columns)\n",
```

`churn/01-telco-customer-churn-data-generator.py` (`filter_entries_after_churn`):

```diff
     # Apply the filtering function for each customer
+    customer_ids = df[customer_id_column]
     filtered_df = df.groupby(customer_id_column, group_keys=False).apply(filter_customer_group)
+    # pandas >= 3: groupby().apply() no longer includes the grouping column in
+    # its result; re-attach it from the pre-groupby frame (identical index).
+    filtered_df[customer_id_column] = customer_ids.loc[filtered_df.index]
     return filtered_df
```

## Integrity record

17 vendored files are byte-for-byte identical to the pinned ref; the two
patched churn files carry exactly the diff above (verified against a fresh
checkout of the ref). `size` in bytes; `patched` marks the two amended files:

```
state     sha256 (first 16)     size  path
identical 222fc1c2119d52ba       1073  LICENSE
patched   1ba6b9283a503869      11205  churn/01-telco-customer-churn-data-generator.py
patched   e15863519edd7dcf      17102  churn/02-telco-churn-model-training.ipynb
identical 813100dcf80838e5       7044  churn/ReadMe.md
identical 9cc9d578684b09db        384  churn/requirements.txt
identical 59d73051b1693887       1871  revenueassurance/01-randomforest-model_server.py
identical 6ade83c7d2d456d2       8366  revenueassurance/01-telco-revass-randomforest-pipeline.py
identical 30a1f8267eea7887        270  revenueassurance/Pipfile
identical 6a459acd43381f4d       4486  revenueassurance/ReadMe.md
identical 623578b83be7e8c8        335  revenueassurance/requirements.txt
identical e5952b751c3712e5       1980  starlink/README.md
identical bb9d4c2933fc99ba       1537  starlink/data/elevation_cache.json
identical 362a56b578287a45   12018472  starlink/data/starlink_data.csv
identical b469c76b7b9f5596       8880  starlink/data/starlink_locations.json
identical ec0bdf2ed7843ddd        140  starlink/requirements.txt
identical a79e6aa99e835cea       7118  starlink/starlink-inference.py
identical ff426a31fe44d8c2       6437  starlink/starlink_model.ipynb
identical b469c76b7b9f5596       8880  starlink/static/starlink_locations.json
identical 3be2ef5c491deda4      14849  starlink/templates/index.html
```

Upstream (pre-patch) hashes of the two patched files, for diffing against the
ref: `churn/01-telco-customer-churn-data-generator.py`
`6b4e318db22f7064...` (10933 bytes) and
`churn/02-telco-churn-model-training.ipynb` `715c28bcb91cb80a...`
(17110 bytes). Re-verify at any time by checking out the ref upstream and
comparing hashes (the two patched files must differ by exactly the diff
above).
