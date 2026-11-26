# Model artifact storage

The chart supports the same three model object keys in two deployment modes:

- `churn/lightgbm-model.txt`
- `fraud/balanced-random-forest.onnx`
- `qoe/starlink-model.onnx`

These are the default release-artifact keys. With `modelTraining.enabled=true`,
the chart instead serves immutable versioned training keys described in
[model training](model-training.md), and the QoE artifact is self-contained ONNX.

All KServe InferenceServices use one storage-spec Secret named `telco-model-storage`.

## In-cluster S3

Set `aws-compatible-storage.enabled=true` to install the pinned
`aws-compatible-storage` subchart. It creates the `telco-model-storage` Service on
port `7480`. The S3 API Route and Ingress remain disabled by default.

Before enabling it, provide every entry under
`modelStorage.bootstrap.artifacts`:

- `source`: the immutable HTTPS release URL for the verified artifact
- `key`: the destination object key shown above
- `version`: the matching model version
- `sha256`: the artifact's 64-character SHA-256 checksum

The current checkout does not contain release binaries, so their checksums are
unavailable and the chart intentionally leaves the source and checksum fields
empty. Enabling in-cluster storage without training or a complete release
manifest fails during Helm rendering. Do not generate substitute release files;
either use verified release artifacts or enable the training profile.

A pre-install Job generates the `telco-model-storage-credentials` Secret at runtime
if it does not already exist. It reconciles those credentials into the
`telco-model-storage` KServe Secret together with:

- `S3_ENDPOINT`
- `AWS_REGION` from `aws-compatible-storage.s3.region`
- `S3_USE_HTTPS`
- `S3_VERIFY_SSL`

Credential values are therefore not committed to the chart or rendered by Helm.

A post-install/post-upgrade Job creates the `telco-models` bucket if needed. For
each artifact, it downloads the release source, verifies its SHA-256, and either
uploads it to the stable key or verifies the existing object. It also checks the
stored model version and source metadata. A source, checksum, version, or
provenance mismatch fails instead of overwriting the destination object.

With in-cluster storage enabled, each model NetworkPolicy allows DNS and only
TCP port `7480` to pods selected as `telco-model-storage`; no private-CIDR
fallback is used.

## External S3

Keep `aws-compatible-storage.enabled=false` for an external S3-compatible
provider. Precreate the shared `telco-model-storage` Secret with the same
KServe keys and provider-specific values, then set the model storage CIDRs in
`churn.networkPolicy.storageCIDRs`, `fraud.networkPolicy.storageCIDRs`, and
`qoe.networkPolicy.storageCIDRs`. The object URIs remain configurable through
each model's `storage.uri`.

Exposing the in-cluster S3 API through `route.s3Api` or `ingress.s3Api` requires
an explicit deployment requirement and an additional authorization boundary. It
is not enabled by this chart.
