# Self-contained model training

Enable `modelTraining.enabled=true` with
`aws-compatible-storage.enabled=true` to train the three models from the pinned
Hugging Face datasets during chart installation. This post-v1 profile supersedes
the original "use existing artifacts only" boundary; release-artifact mode
remains the default.

The training workflow:

1. Resolves the existing pinned churn, RAFM, and Starlink dataset revisions.
2. Applies the prediction-tool feature order and categorical encodings.
3. Performs deterministic `train_test_split` calls with the configured seed.
4. Trains LightGBM churn, BalancedRandomForest fraud, and a PyTorch Starlink
   Transformer QoE model.
5. Evaluates each model and records a validation prediction.
6. Exports churn as native LightGBM text and fraud and QoE as self-contained
   ONNX with embedded feature scaling where required.
7. Publishes each artifact and canonical provenance manifest to project-owned S3.

Training keys include the model version:

- `trained/churn/<version>/lightgbm-model.txt`
- `trained/fraud/<version>/balanced-random-forest.onnx`
- `trained/qoe/<version>/starlink-model.onnx`

Each `<artifact>.manifest.json` records the dataset source and revision, feature
order, categorical encodings, hyperparameters, split, metrics, validation
prediction, model version, and SHA-256. Publication is idempotent for an exact
manifest and checksum. A changed model version, source revision, configuration,
or checksum under the same key fails before writing.

Training can publish only to the chart-managed `telco-model-storage` Service and
`telco-models` bucket. Credentials come from the existing
`telco-model-storage` Secret and are never rendered as values. The Job can reach
cluster DNS, the in-cluster S3 Service on port `7480`, and HTTPS port `443` for
the pinned Hugging Face datasets.

Example:

```bash
helm upgrade --install telco ./chart \
  --namespace telco-agent \
  --set aws-compatible-storage.enabled=true \
  --set modelTraining.enabled=true
```

To deploy a new model, change the relevant `*.model.version` before running
Helm. The chart computes a new versioned object key, so the prior artifact and
manifest remain available for rollback. Reinstall the prior chart values to
return to the prior version. Never change an existing versioned key to point to
a different artifact.
