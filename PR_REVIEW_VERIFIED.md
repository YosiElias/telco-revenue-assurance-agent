# Telco revenue assurance app — verified PR review

Reviewed the entire app introduced between `origin/main` (`a9431240`) and PR head `e268d22c`, including all 30 findings in [PROJECT_REVIEW.md](PROJECT_REVIEW.md) and the uncommitted README and deployment edits. “Original” identifies a related comment by its section and item number. Unmarked comments are additional findings. Source links point to the reviewed commit. Links marked **working tree** identify local edits. P1 flags a release blocker, data loss, incorrect analyst results, or credential exposure. P2 flags a narrower issue with a concrete trigger.

## Build and deployment

### P1 · Bring the seeded database build files into this PR

`make build-all-images` asks Docker to build the preloaded PostgreSQL image from `deploy/build/pgvector-seeded/`. That path is missing from this PR branch. The recipe already exists on `fork-el/dev` in `beac7a47`. It starts with PostgreSQL 17 with pgvector and copies in SQL that PostgreSQL runs when it initializes an empty database. Can we bring that commit into this branch so the build works from a fresh checkout? Deploying with `PGVECTOR_IMAGE=` installs plain PostgreSQL and runs the data generator in the cluster. That gives the app demo data without building the preloaded image. [Makefile:109][src-2] · [Makefile:25][src-4] · [deploy/Makefile:364][src-5] · [Seeded image Dockerfile](https://github.com/elhadjici/telco-revenue-assurance-agent/blob/beac7a477e8b36abb641563d5bfb96dccbc33c41/deploy/build/pgvector-seeded/Dockerfile#L1-L3)

### P1 · Wait for the models before starting bulk scoring

Training saves a LightGBM model file for churn and ONNX model files for fraud and network quality, plus a `model-settings.json` file for each, in S3. Later, KServe starts an MLServer pod for each model. The pod gets those files from S3 and loads the model so it can answer prediction requests. `verify-serving` succeeds as soon as the three deployment objects exist. If scoring starts while a pod is still loading its model, the request can fail and scoring skips that batch. Can we use `oc wait --for=condition=Ready=True` for all three InferenceServices before starting scoring? The three runtimes already check their model-specific `/v2/models/<name>/ready` endpoints, and the Makefile already uses this type of wait for the quickstart’s LLM. *Original 14.1.* [deploy/Makefile:330][src-12] · [deploy/Makefile:387][src-13] · [scoring/score.py:68][src-32] · [Model readiness probe](https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/deploy/serving/churn-servingruntime.yaml#L44-L51) · [Existing LLM wait](https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/Makefile#L152)

### P2 · Use one supported bucket name for the quickstart

`S3_BUCKET` looks configurable, but the QoE training submission only uses it for the output. For example, after the proposed bucket-creation change, the uploader can put `starlink_data.csv` in `telco-demo` while training still reads it from `mybucket`. Can we drop the custom bucket-name option and document `mybucket` as the quickstart’s bucket? A fresh S4 install creates it. An external S3 service can use a different host and credentials, provided it has a bucket named `mybucket`. [S4 bucket default][src-17] · [QoE input path][src-19] · [QoE submission arguments][src-20] · [working tree · deploy/Makefile:143][src-21] · [working tree · README.md:114](README.md#L114)

### P2 · Honor the documented external S3 host in DSPA

DSPA (Data Science Pipelines Application) configures the OpenShift AI pipeline server. `deploy-pipelines` passes both `S3_HOST`, the configured storage server name, and `S3_HOST_FQDN`, a hardcoded full DNS name for the in-cluster S4 service. The DSPA template reads only `S3_HOST_FQDN`. With the documented external host override, it uses the external HTTPS scheme and port 443 with the internal hostname. The pipeline server can then fail to connect to storage. Can we render the DSPA host from `S3_HOST` and keep the full internal DNS name as the default? [Documented override](https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/deploy/Makefile#L34) · [Both variables](https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/deploy/Makefile#L269-L270) · [DSPA storage config](https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/deploy/values/dspa/dspa.yaml#L27)

*Original 12.2.*

## Scoring and analyst-facing results

### P1 · Fail the scoring Job when predictions are missing

A scoring run is a Kubernetes Job (a program the cluster runs to completion). It reads customer IDs from the database and sends them to three models in batches. The models estimate churn (whether a customer will leave), fraud, and quality of experience (QoE, a measure of service quality). Deployment uses the Job’s exit status to decide whether scoring finished. Here the progress counter advances by the size of the batch even when the model call fails.

**Select on GitHub** [scoring/score.py#L64-L70](https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/scoring/score.py#L64-L70)

```python
        try:
            predictions = predict_batch("churn", batch)
            for pred in predictions:
                churn_results[pred["customer_id"]] = pred
        except Exception as exc:
            log.warning("Churn batch %d-%d failed: %s", i, i + BATCH_SIZE, exc)
        log.info("  churn: %d/%d", min(i + BATCH_SIZE, total), total)
```

**Review comment**

Each model loop catches batch exceptions and continues. When every predictor call fails, the Job commits empty batches, exits successfully, and satisfies the deployment’s completion check. An operator sees a successful run even though the dashboard has no new scores. Track expected and successfully scored IDs per model, retry recoverable errors, and exit nonzero when coverage is incomplete. *Original 7.1, 14.2.* [scoring/score.py:68][src-32] · [scoring/score.py:81][src-33] · [scoring/score.py:94][src-34] · [scoring/score.py:148][src-35] · [deploy/Makefile:349][src-36]

### P1 · Preserve successful QoE scores across partial failures

The churn and service-quality models run separately. The scorer keeps two sets of results keyed by customer ID, then builds one database update per customer. The list below decides both who gets an update and what QoE value it contains. A missing lookup produces `None`, which the database stores as `NULL` (no value).

**Select on GitHub** [scoring/score.py#L100-L103](https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/scoring/score.py#L100-L103)

```python
    churn_rows = [
        (pred["label"] == 1, pred["churn_probability"], qoe_results.get(cid, {}).get("qoe_score"), cid)
        for cid, pred in churn_results.items()
    ]
```

**Review comment**

The customer update iterates over `churn_results`. A customer whose QoE prediction succeeds and whose churn batch fails receives no update. In the reverse case, the update writes SQL `NULL` over the customer’s previous QoE score and advances the scoring timestamp. Write each successful model result independently, or commit a complete set of results atomically for each customer. [scoring/score.py:101][src-37] · [scoring/score.py:111][src-38]

### P1 · Score the transactions represented by the dashboard’s fraud rate

A customer can make several transactions. The fraud model judges an individual transaction, and the dashboard reports the share of scored transactions flagged as suspicious. For that rate to describe the full history, the scorer needs a verdict for each transaction and a way to match the verdict to the row it examined.

**Select on GitHub** [scoring/score.py#L131-L138](https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/scoring/score.py#L131-L138)

```sql
            UPDATE transactions
               SET predicted_fraud = %s
             WHERE transaction_id = (
                   SELECT transaction_id FROM transactions
                    WHERE customer_id = %s
                    ORDER BY transaction_id DESC
                    LIMIT 1
             )
```

**Review comment**

The predictor fetches each customer’s entire transaction history to select one row. The scorer then writes one verdict per customer to the highest transaction ID. Every older transaction can remain unscored. For a customer with two transactions, flagging the latest makes the card report 100% of transactions flagged even though only one of two was examined. The product calls for per-transaction flags. Score by transaction ID, carry that ID through the write, and expose the scored denominator so incomplete coverage is visible. *Original 5.2.* [scoring/score.py:78][src-39] · [tools/predictor/client.py:174][src-40] · [scoring/score.py:133][src-41] · [backend/routes/metrics.py:30][src-42] · [frontend/src/components/DashboardMetricsPanel.tsx:40][src-43] · [.qs-factory/prds/prd.md:74][src-44]

### P1 · Keep explicit customer IDs when an analyst switches customers

During a chat, the analyst can ask for a list of customers and then say “score those customers.” The agent saves the IDs from the list so the predictor can resolve “those.” A later instruction such as “score customer B” already identifies the customer. The code below decides which IDs the model actually receives.

**Select on GitHub** [agent/runner.py#L274-L278](https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/agent/runner.py#L274-L278)

```python
        if not real_ids:
            log.warning("No real IDs cached for session %s — using LLM-provided IDs", session_id)
            return arguments
        log.info("Substituting LLM customer_ids with %d real IDs for %s", len(real_ids), tool_name)
        return {**arguments, "customer_ids": real_ids[:10]}
```

**Review comment**

After `list_customers` returns customer A, the session caches that list. A later explicit request for customer B can have B in the recorded tool call and A in the request actually sent to the predictor. The analyst can receive A’s verdict for B. Preserve explicit IDs, scope inferred selections to the relevant turn, and record the IDs that were actually scored. [agent/runner.py:174][src-45] · [agent/runner.py:183][src-46] · [agent/runner.py:187][src-47] · [agent/runner.py:278][src-48] · [agent/config.py:80][src-49]

### P1 · Exclude already-lost customers from active revenue at risk

Revenue at risk estimates how much of today’s customer billing the company could still protect with a retention offer. The database records two facts for each customer. `has_churned` says whether they have already left, and `predicted_churn` says whether the model thinks they will leave. A bill belongs in this total when the customer is still active and the model flags them.

**Select on GitHub** [backend/routes/metrics.py#L23-L25](https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/backend/routes/metrics.py#L23-L25)

```sql
        SUM(CASE WHEN COALESCE(predicted_churn, false) THEN avg_bill_amount ELSE 0.0 END) AS revenue_at_risk
    FROM customers
    WHERE predicted_churn IS NOT NULL
```

**Review comment**

Both the dashboard and the agent add the bill for every predicted churner, including customers marked `has_churned=true`. With a $100 already-lost customer predicted to churn and a $30 active customer predicted to stay, the dashboard query returns $100 of “Active customer billing exposed to churn.” Use the observed active status to select the retention cohort in both queries, then apply the prediction to that cohort. [backend/routes/metrics.py:23][src-50] · [tools/data-fetch/main.py:260][src-51] · [frontend/src/components/DashboardMetricsPanel.tsx:28][src-52] · [data-generator/generate.py:196][src-53]

### P1 · Return a valid dashboard response before the first score

The dashboard requests its customer, fraud, and service-quality summaries together. Customers can exist before any predictions have been saved. At that point the count of scored customers meeting a condition should be zero, a value the dashboard can display. In this query the condition inside `SUM` handles individual rows, while the `WHERE` clause can remove every row before the sum is calculated.

**Select on GitHub** [backend/routes/metrics.py#L22-L25](https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/backend/routes/metrics.py#L22-L25)

```sql
        SUM(CASE WHEN NOT COALESCE(predicted_churn, false) THEN 1 ELSE 0 END)          AS active_count,
        SUM(CASE WHEN COALESCE(predicted_churn, false) THEN avg_bill_amount ELSE 0.0 END) AS revenue_at_risk
    FROM customers
    WHERE predicted_churn IS NOT NULL
```

**Review comment**

When every `predicted_churn` is NULL, the customer query’s filter selects zero rows. Its `SUM` returns NULL for `active_count`, and the response model requires an integer. This makes the entire dashboard request fail, including any usable fraud or QoE results. Return zero for the empty count and exercise this state in the metrics tests. All three tests currently stop at the missing fourth mock query, and the empty-state fixture supplies an artificial zero for this field. Update the four result sets and include the missing revenue and fraud totals. *Original 15.2.* [backend/routes/metrics.py:22][src-54] · [backend/routes/metrics.py:86][src-55] · [backend/routes/metrics.py:93][src-56] · [backend/models.py:22][src-57] · [backend/tests/test_metrics.py:35][src-58] · [backend/tests/test_metrics.py:88][src-59]

### P1 · Score the latest billing cycle for each customer

The source data can contain multiple bills for one customer. The generator builds the profile that the churn model reads when an analyst asks for a prediction. That profile needs two different views of the history. Current features come from the most recent billing cycle, while the average bill draws on all cycles. The choice of row below determines which cycle represents the customer.

**Select on GitHub** [data-generator/generate.py#L201-L208](https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/data-generator/generate.py#L201-L208)

```python
    raw["_date"] = pd.to_datetime(raw["BillingCycleStart"])

    snap_idx  = (
        raw.groupby("CustomerID")
        .apply(lambda g: g.sample(1, random_state=int(rng.integers(2**31))).index[0],
               include_groups=False)
    )
    customers = raw.loc[snap_idx].drop(columns="_date").join(avg_bill, on="CustomerID")
```

**Review comment**

The generator calculates the billing date, samples one random row from each customer’s history, then discards the date and persists that row as the customer profile. The churn predictor consequently scores historical features even when a newer cycle exists. The product specifies the latest `BillingCycleStart` and retention of the underlying cycles. Preserve the source cycles and select the latest deterministically for inference, while keeping the all-cycle bill average. [data-generator/generate.py:201][src-60] · [data-generator/generate.py:205][src-61] · [tools/predictor/predictors.py:405][src-62] · [.qs-factory/prds/prd.md:65][src-63]

### P1 · Preserve source churn labels when building the demo cohort

The demo needs customers who are still available for retention offers. The source field `has_churned` records a past event, and the agent relies on it when looking up active customers. The generator has a configurable limit on the proportion of former customers in the demo. How it enforces that limit determines whether the agent can trust this field.

**Select on GitHub** [data-generator/generate.py#L593-L597](https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/data-generator/generate.py#L593-L597)

```python
    max_churned = max(1, int(len(customers) * args.max_churn_rate))
    churned_idx = customers.index[customers["has_churned"]].tolist()
    if len(churned_idx) > max_churned:
        flip = rng.choice(churned_idx, size=len(churned_idx) - max_churned, replace=False)
        customers.loc[flip, "has_churned"] = False
```

**Review comment**

Whenever the source churn rate exceeds the configured cap, the generator randomly changes some `has_churned=true` records to false. Agent lookups for active customers can then select people recorded as already lost in the source. If a particular cohort mix is needed, sample records with their labels intact. The written generation rules explicitly require preserving those labels. [data-generator/generate.py:553][src-64] · [data-generator/generate.py:597][src-65] · [tools/data-fetch/main.py:68][src-66] · [.qs-factory/prds/prd.md:57][src-67]

### P1 · Derive the dashboard’s geographic regions from locations

An analyst can compare service quality across regions to locate a network problem. The generator gives each source location a region ID, and the dashboard and chat translate each ID into a geographic name. For “North has poor service” to describe an observation, the locations assigned to North must be identifiable independently of the quality measured there.

**Select on GitHub** [data-generator/generate.py#L256-L258](https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/data-generator/generate.py#L256-L258)

```python
    # Assign each row to a QoE tier (0 = worst, n_regions-1 = best)
    # pd.qcut creates equal-sized buckets based on qoe_score quantiles.
    df["cluster"] = pd.qcut(df["qoe_score"], q=n_regions, labels=False)
```

**Review comment**

The generator assigns region IDs by QoE-score quantile. The lowest-scoring quarter of source locations therefore gets ID 0, which the UI and agent call “North,” regardless of latitude or longitude. An analyst investigating a regional outage sees a geographic explanation built into the label. Define regions from the coordinates and persist their names before applying the intended QoE–churn coupling. [data-generator/generate.py:258][src-68] · [frontend/src/api/metrics.ts:4][src-69] · [agent/config.py:15][src-70] · [.qs-factory/prds/prd.md:60][src-71]

### P2 · Let the analyst trigger and observe a scoring run

Opening the dashboard reads scores already stored in the database. Producing fresh scores requires a separate background run that can take time. In the specified demo, the analyst starts that run from the page and can tell when the displayed results are ready. This is the page code that currently loads those results.

**Select on GitHub** [frontend/src/pages/DashboardPage.tsx#L14-L20](https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/frontend/src/pages/DashboardPage.tsx#L14-L20)

```tsx
  useEffect(() => {
    fetchDashboardData()
      .then(setData)
      .catch((err: unknown) =>
        setError(err instanceof Error ? err.message : "Failed to load metrics"),
      );
  }, []);
```

**Review comment**

The specified demo starts when the analyst triggers scoring from the dashboard. The page only fetches metrics on mount, and the backend registers health, chat, and metrics routes. Today an operator must launch the Kubernetes Job to refresh scores. Add a scoring action and a run-status response so the dashboard can refresh after completion. Reapplying the same Job during its ten-minute retention reuses the previous completion. Give each run its own identity. *Original 7.2.* [frontend/src/pages/DashboardPage.tsx:14][src-72] · [backend/main.py:59][src-73] · [deploy/build/scoring/job.yaml:4][src-74] · [.qs-factory/prds/prd.md:25][src-75]

### P2 · Preserve zero when ranking regional risk

When an analyst asks which region is safest, the data service compares the rates and gives the agent a region to name. A measured fraud rate of zero means none of the scored transactions were flagged. A missing rate means there is no measurement. Python’s `or` selects the fallback for either value, which changes the ranking before the agent sees it.

**Select on GitHub** [tools/data-fetch/main.py#L292-L296](https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/tools/data-fetch/main.py#L292-L296)

```python
        worst_churn = max(groups, key=lambda r: r["churn_rate"] or 0, default=None)
        best_churn  = min(groups, key=lambda r: r["churn_rate"] or 1, default=None)
        worst_fraud = max(groups, key=lambda r: r["fraud_rate"] or 0, default=None)
        best_fraud  = min(groups, key=lambda r: r["fraud_rate"] or 1, default=None)
        worst_qoe   = min(groups, key=lambda r: r["avg_qoe_score"] or 100, default=None)
```

**Review comment**

The grouped query uses `rate or 1` when choosing the safest region and `score or 100` when choosing the worst QoE. With regions at 0% and 5% fraud, the tool identifies the 5% region as safest. Zero churn and zero QoE have the same problem. Handle missing values explicitly so zero participates in the comparison. The agent is instructed to quote these precomputed rankings. [tools/data-fetch/main.py:293][src-76] · [tools/data-fetch/main.py:295][src-77] · [tools/data-fetch/main.py:296][src-78] · [agent/config.py:147][src-79]

### P2 · Intersect the two cohorts when computing overlap

An analyst might ask, “Of the customers likely to leave, how many also have fraud?” The first condition defines the group being counted. The numerator must count only members of that same group who meet the second condition. Here each dictionary entry holds one condition for a database field, so assigning a second value to the same entry replaces the first.

**Select on GitHub** [tools/data-fetch/main.py#L185-L193](https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/tools/data-fetch/main.py#L185-L193)

```python
        overlap_filters = {**base_filters}
        if cross_has_fraud is not None:
            overlap_filters["has_fraud"] = cross_has_fraud
        if cross_predicted_churn is not None:
            overlap_filters["predicted_churn"] = cross_predicted_churn

        base = await _count(base_filters)
        overlap = await _count(overlap_filters)
        pct = round(overlap / base * 100, 1) if base > 0 else 0.0
```

**Review comment**

The cross-count endpoint copies the base filters and then overwrites any field also present in the second filter. With one predicted churner and two predicted non-churners, asking how many churners are also non-churners produces 2 out of 1, or 200%. Apply both predicates to the numerator, or reject contradictory filters. The agent is instructed to repeat the returned interpretation verbatim. [tools/data-fetch/main.py:185][src-80] · [tools/data-fetch/main.py:193][src-81] · [agent/config.py:119][src-82]

## Credentials and access

### P1 · Replace the published storage credentials before exposing the Routes

The storage service holds training data and model files. It has a browser interface for administrators and an S3 API (an interface programs use to read and write files). An OpenShift Route makes a service reachable from outside the cluster. The chart enables both Routes below, so a fresh installation needs credentials unique to that installation.

**Select on GitHub** [deploy/helm/aws-compatible-storage/values.yaml#L15-L18](https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/deploy/helm/aws-compatible-storage/values.yaml#L15-L18)

```yaml
  route:
    enabled: true
    s3Api:
      enabled: true
```

**Review comment**

The default install creates external Routes for the storage UI and S3 API with the same credentials published in the chart. Anyone who can reach the Routes and use those defaults can modify demo data and model artifacts. This bucket also supplies the joblib files the predictor deserializes. Generate or require per-install credentials for both interfaces, pass them through Secrets, and limit artifact writes to the training identity. *Original 12.1, 6.2.* [deploy/helm/aws-compatible-storage/values.yaml:9][src-83] · [deploy/helm/aws-compatible-storage/values.yaml:13][src-84] · [deploy/helm/aws-compatible-storage/values.yaml:16][src-85] · [Makefile:38][src-86] · [tools/predictor/features.py:126][src-87]

### P1 · Authenticate the externally routed chat and inference entry points

A chat session stores one analyst’s conversation. The browser sends the session ID when adding a message or deleting the conversation, and the backend calls OGX (the service that runs language-model requests) to generate replies. Before acting on a session, the backend needs to identify the analyst and check that the session belongs to them. The delete handler shows where that check matters.

**Select on GitHub** [backend/routes/chat.py#L22-L24](https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/backend/routes/chat.py#L22-L24)

```python
@router.delete("/sessions/{session_id}", status_code=204)
async def delete_session(session_id: str, request: Request):
    request.app.state.runner.delete_session(session_id)
```

**Review comment**

The backend Route and frontend’s `/api/` proxy both lead to handlers that accept chat requests without an analyst identity. A caller with Route access can open sessions and consume inference, and a caller who knows a session ID can submit turns or delete it. OGX also defaults to an external Route with empty auth settings. Apply the specified OpenShift authentication at the exposed entry points, enforce session ownership, and keep internal inference access private. *Original 4.2.* [backend/routes/chat.py:15][src-88] · [backend/routes/chat.py:22][src-89] · [deploy/helm/backend/values.yaml:51][src-90] · [frontend/nginx/default.conf.template:2][src-91] · [deploy/helm/ogx-ai/values.yaml:39][src-92] · [deploy/helm/ogx-ai/values.yaml:208][src-93] · [.qs-factory/designs/architecture-spec.yaml:321][src-94]

### P1 · Keep the remote LLM bearer token out of manifests and deploy logs

In remote mode, OGX connects to a separately hosted language model. Its bearer token is a credential that authorizes requests to the model. Helm fills the template below to create a ConfigMap, a Kubernetes object for ordinary application settings. Any token inserted here becomes part of the deployed configuration.

**Select on GitHub** [deploy/helm/ogx-ai/templates/configmap.yaml#L26-L30](https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/deploy/helm/ogx-ai/templates/configmap.yaml#L26-L30)

```yaml
        provider_type: remote::vllm
        config:
          base_url: {{ $model.url }}
          api_token: {{ $model.apiToken | default "fake" }}
          max_tokens: {{ $model.maxTokens | default 4096 }}
```

**Review comment**

Supplying `LLM_API_TOKEN` puts its literal value in the OGX run ConfigMap and the init container’s command in the Deployment. Rendering with a dummy token showed it in both resources. Readers with access to either resource can recover the credential, and Make echoes the expanded recipe during deployment. Accept an existing Secret reference and resolve the token inside the containers. Pass only the Secret name and key through Make and Helm. [deploy/helm/ogx-ai/templates/configmap.yaml:29][src-95] · [deploy/helm/ogx-ai/templates/deployment.yaml:66][src-96] · [deploy/Makefile:266][src-97] · [Makefile:85][src-98]

### P1 · Use verified HTTPS for the remote LLM token

OGX contacts the remote language model twice. A startup check waits for the endpoint to respond, and the provider later sends inference requests. Both can send the same token. HTTPS encrypts the connection, and checking the server certificate confirms which endpoint receives it. In the startup check below, the `k` option disables that certificate check.

**Select on GitHub** [deploy/helm/ogx-ai/templates/deployment.yaml#L70-L75](https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/deploy/helm/ogx-ai/templates/deployment.yaml#L70-L75)

```bash
                echo "Waiting for $url..."
                curl_options=("-ksf" "$url")
                if [[ -n "$auth" ]]; then
                  curl_options+=("-H" "Authorization: Bearer $auth")
                fi
                until curl "${curl_options[@]}"; do
```

**Review comment**

The remote deployment example pairs an HTTP URL with a bearer token. Following it sends the token over plaintext. Switching the example to HTTPS addresses only part of the problem because the OGX init container uses `curl -k` with the same token and the provider defaults to `tls_verify: false`. Document HTTPS, trust the endpoint’s CA, and enable certificate verification in both paths. [README.md:72][src-99] · [deploy/helm/ogx-ai/templates/deployment.yaml:71][src-100] · [deploy/helm/ogx-ai/templates/configmap.yaml:31][src-101]

### P1 · Verify the KFP Route before sending the OpenShift login token

Training jobs are submitted through Kubeflow Pipelines (KFP), which the deployment reaches through an OpenShift Route. The command passes the operator’s current cluster login token so KFP can authorize the request. Before sending that token, the client needs to verify that the server certificate belongs to the intended endpoint.

**Select on GitHub** [demo/pipelines/03-telco-churn-kfp-pipeline.py#L322-L326](https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/demo/pipelines/03-telco-churn-kfp-pipeline.py#L322-L326)

```python
    client = kfp.Client(
        host=kubeflow_endpoint,
        existing_token=bearer_token,
        verify_ssl=False,
    )
```

**Review comment**

The root Makefile obtains the current user’s bearer token with `oc whoami -t`. All three training clients and the verification client send it with certificate verification disabled. A misdirected connection can disclose a token carrying the user’s cluster permissions. Use system trust or a configurable cluster CA for submissions, polling, and the authenticated readiness check. *Original 9.1.* [Makefile:60][src-102] · [demo/pipelines/03-telco-churn-kfp-pipeline.py:325][src-103] · [demo/pipelines/01-telco-revass-randomforest-pipeline.py:392][src-104] · [demo/pipelines/starlink_qoe_pipeline.py:598][src-105] · [demo/scripts/verify_pipelines.py:52][src-106] · [deploy/Makefile:318][src-107]

## Model evaluation and interfaces

### P2 · Hold out customers when evaluating churn

The churn pipeline learns from historical bills and evaluates its predictions against known outcomes on a test set. One person can contribute several billing cycles. To measure how well the model handles a new customer, every cycle for any one customer must stay on the same side of the training/test split. The customer ID is how the pipeline can keep those rows together.

**Select on GitHub** [demo/pipelines/03-telco-churn-kfp-pipeline.py#L50-L56](https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/demo/pipelines/03-telco-churn-kfp-pipeline.py#L50-L56)

```python
    if "CustomerID" in data.columns:
        cols_to_drop.append("CustomerID")

    X = data.drop(columns=cols_to_drop)
    y = data["HasChurned"]

    X_train, X_test, y_train, y_test = train_test_split(X, y, test_size=0.3, random_state=42)
```

**Review comment**

The training code drops `CustomerID` before splitting billing-cycle rows. Replaying its seeded split on the source dataset put 14,985 customers in both partitions. Of 33,766 test rows, 30,331 belong to a customer already seen during training. The reported scores therefore cannot establish performance on unseen customers. Split by customer before discarding the ID and use a chronological holdout if the metric is intended to measure future-cycle prediction. [demo/pipelines/03-telco-churn-kfp-pipeline.py:50][src-108] · [demo/pipelines/03-telco-churn-kfp-pipeline.py:56][src-109] · [demo/pipelines/03-telco-churn-kfp-pipeline.py:130][src-110]

### P2 · Fit QoE preprocessing on training data only

Before training the service-quality model, the pipeline converts weather and season names to numbers and puts numeric features on a common scale. These preparation steps learn from the examples supplied to them. For a test to represent future observations, its rows should pass through the same conversion rules a deployed model would already have when new data arrives.

**Select on GitHub** [demo/pipelines/starlink_qoe_pipeline.py#L80-L85](https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/demo/pipelines/starlink_qoe_pipeline.py#L80-L85)

```python
    scaler = StandardScaler()
    X_scaled = pd.DataFrame(scaler.fit_transform(X), columns=features)

    X_train, X_test, y_train, y_test = train_test_split(
        X_scaled, y, test_size=0.2, random_state=42
    )
```

**Review comment**

The season and weather encoders learn their categories from all rows, and the scaler uses all rows to calculate its means and variances. Only then does the code split off the test set. Evaluation therefore uses information unavailable when scoring newly observed rows. Split first, fit on training rows, and use those fitted artifacts to transform the test and serving inputs. *Original 9.2.* [demo/pipelines/starlink_qoe_pipeline.py:61][src-111] · [demo/pipelines/starlink_qoe_pipeline.py:81][src-112] · [demo/pipelines/starlink_qoe_pipeline.py:83][src-113]

### P2 · Publish the churn probability type in the serving metadata

The churn model returns a probability such as 0.8. The predictor reads that number and converts it into a yes/no verdict using a 0.5 threshold. The training pipeline also exports a settings file to tell the model server and its clients what kind of number to expect. `INT64` describes a whole number, while `FP64` can represent a fractional probability.

**Select on GitHub** [demo/pipelines/03-telco-churn-kfp-pipeline.py#L242-L244](https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/demo/pipelines/03-telco-churn-kfp-pipeline.py#L242-L244)

```python
        "outputs": [
            {"name": "predict", "datatype": "INT64", "shape": [-1]},
        ],
```

**Review comment**

The exporter writes `predict: INT64` to MLServer’s metadata. Both predictor paths require an FP64 probability, and the batch path derives labels from that probability. A response matching the advertised INT64 type is rejected. Align the published schema with the native booster’s probability output and check a served response against it. A live serving check would establish which datatype this runtime emits. *Original 6.1.* [demo/pipelines/03-telco-churn-kfp-pipeline.py:169][src-114] · [demo/pipelines/03-telco-churn-kfp-pipeline.py:243][src-115] · [tools/predictor/predictors.py:408][src-116] · [tools/predictor/predictors.py:468][src-117]

### P2 · Reconcile the frozen tool contract with the callable interface

A tool contract lists the names and types of inputs that callers can send. Here the project has a checked-in contract for developers, a parameter description shown to the language model, and Python functions that execute the calls. They must agree for a valid request to reach the data service. For example, the contract requires a table name, while the function below exposes a grouping field.

**Select on GitHub** [agent/tools.py#L165-L168](https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/agent/tools.py#L165-L168)

```python
def query_db(group_by: str = "region_id") -> dict:
    """Query aggregated customer stats grouped by region. Returns churn rate, avg QoE score, and revenue at risk per group."""
    try:
        r = httpx.get(f"{_DATA_FETCH_URL}/customers/grouped", params={"group_by": group_by}, timeout=_TIMEOUT)
```

**Review comment**

A caller following the checked-in contract must pass `table` to `query_db`. The implementation accepts only `group_by`, so even the minimal documented call fails with an unexpected keyword argument. The prediction schemas also prescribe domain records while the running tools accept customer IDs. The OpenAI schema also advertises boolean and integer filters as strings. Align the contract and generated parameter types, then validate a documented call against the dispatcher. *Original 3.1, 3.2.* [agent/tools.py:165][src-118] · [docs/contracts/tools.json:12][src-119] · [docs/contracts/tools.json:95][src-120] · [agent/tools.py:134][src-121] · [agent/runner.py:53][src-122] · [agent/config.py:173][src-123] · [agent/runner.py:285][src-124]

## Alternate install paths and PR checks

### P2 · Fix the manual quick-deploy example

The manual deployment guide installs one component at a time with Helm (the tool that turns chart settings into cluster resources). The data service needs database credentials, the predictor needs the data service address, and the browser interface needs the backend address. Someone following the guide in a new project relies on these commands to supply those connections.

**Select on GitHub** [deploy/DEPLOY_README.md#L31-L35](https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/deploy/DEPLOY_README.md#L31-L35)

```bash
# 1. Deploy infrastructure (PostgreSQL, OGX, tools)
helm install pgvector   ./helm/pgvector   -n <namespace>
helm install ogx-ai     ./helm/ogx-ai     -n <namespace>
helm install data-fetch ./helm/tools/data-fetch -n <namespace>
helm install predictor  ./helm/tools/predictor  -n <namespace>
```

**Review comment**

Its data-fetch and data-generation installs both fail during Helm rendering because the commands omit database credentials. The predictor command also fails schema validation with empty image and data-fetch values. The sequence skips the backend, and the frontend install leaves `BACKEND_URL` empty, producing `proxy_pass ;` at startup. Point the guide to the root deployment command or supply a complete manual sequence. Give the frontend a usable backend URL or validate it at Helm render time. *Original 5.1, 8.1, 13.1.* [deploy/DEPLOY_README.md:34][src-125] · [deploy/DEPLOY_README.md:41][src-126] · [deploy/helm/tools/data-fetch/templates/secret.yaml:16][src-127] · [deploy/helm/data-generator/templates/secret.yaml:16][src-128] · [deploy/helm/tools/predictor/values.yaml:3][src-129] · [deploy/helm/frontend/values.yaml:67][src-130] · [frontend/nginx/default.conf.template:2][src-91]

### P2 · Fix the backend chart’s managed-Secret branch

The backend reads its database connection string from a Kubernetes Secret (an object for credentials). Operators can supply an existing Secret or ask the chart to create one. In both cases, the Deployment must name the entry inside the Secret. This template helper supplies that name after `key:` in the generated YAML, where a line break changes how the field is read.

**Select on GitHub** [deploy/helm/backend/templates/_helpers.tpl#L33-L39](https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/deploy/helm/backend/templates/_helpers.tpl#L33-L39)

```gotemplate
{{- define "backend.secretKey" -}}
{{- if .Values.database.existingSecret }}
{{- .Values.database.existingSecretKey }}
{{- else }}
DATABASE_URL
{{- end }}
{{- end }}
```

**Review comment**

Providing a database username and password still makes `helm template` fail. The helper emits a newline before `DATABASE_URL`, placing it at column one below `key:`. Trim the helper output and render-test this documented configuration. The root Makefile exercises the working existing-Secret branch. *Original 4.1.* [deploy/helm/backend/templates/_helpers.tpl:36][src-131] · [deploy/helm/backend/templates/deployment.yaml:36][src-132] · [deploy/helm/backend/values.yaml:26][src-133] · [deploy/Makefile:278][src-134]

### P2 · Regenerate the storage dependency lock

The storage chart includes another Helm chart as a dependency. `Chart.yaml` declares where to obtain it, and `Chart.lock` records the resolved dependency for repeatable builds. The repository already contains a packaged copy, so installing from that copy and rebuilding it from the lock exercise different paths.

**Select on GitHub** [deploy/helm/aws-compatible-storage/Chart.lock#L1-L4](https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/deploy/helm/aws-compatible-storage/Chart.lock#L1-L4)

```yaml
dependencies:
- name: aws-compatible-storage
  repository: file:///Users/ecisse/Downloads/ai-architecture-charts/aws-compatible-storage/helm
  version: 0.2.0
```

**Review comment**

`helm dependency build` rejects the lock as out of sync. It records a developer-local `file://` repository while the declaration specifies HTTPS. The vendored archive allows a normal render today, but a clean dependency rebuild fails. Regenerate the lock against the declared repository. *Original 2.1.* [deploy/helm/aws-compatible-storage/Chart.lock:3][src-135] · [deploy/helm/aws-compatible-storage/Chart.yaml:10][src-136]

### P2 · Make the OGX integration test installable

The OGX integration test installs several services together so they can be tested as a group. Its test chart lists each required chart with a version and a source. During setup, Helm resolves those dependencies before any service can start. Each relative `file://` path below is resolved from the test chart’s directory.

**Select on GitHub** [deploy/helm/ogx-ai/tests/Chart.yaml#L10-L19](https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/deploy/helm/ogx-ai/tests/Chart.yaml#L10-L19)

```yaml
dependencies:
  - name: llm-service
    version: "0.5.9"
    repository: "file://../../llm-service/helm"
  - name: ogx-ai
    version: "0.8.6"
    repository: "file://../helm"
  - name: pgvector
    version: "0.5.5"
    repository: "file://../../pgvector/helm"
```

**Review comment**

Its `make install` first resolves dependencies from nonexistent nested `helm/` directories. The three included charts also have different versions from the requested pins, and the two pipeline charts have no local source here. Correct the dependency locations and versions, including the optional dependencies, then regenerate the test lock. *Original 11.1.* [deploy/helm/ogx-ai/tests/Makefile:28][src-137] · [deploy/helm/ogx-ai/tests/Chart.yaml:13][src-138] · [deploy/helm/ogx-ai/tests/Chart.yaml:23][src-139] · [deploy/helm/llm-service/Chart.yaml:18][src-140] · [deploy/helm/ogx-ai/Chart.yaml:18][src-141] · [deploy/helm/pgvector/Chart.yaml:18][src-142]

### P2 · Connect local dashboard requests to the backend

During local development, Vite serves the dashboard page and FastAPI serves the application data. The page requests a relative URL, so the browser sends the metrics request back to the host and port that served the page. The Vite server settings are where that request can be forwarded to FastAPI.

**Select on GitHub** [frontend/vite.config.ts#L15-L17](https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/frontend/vite.config.ts#L15-L17)

```typescript
  server: {
    host: true,
  },
```

**Review comment**

The documented `npm run dev` starts Vite, but the frontend fetches `/api/metrics/dashboard` from that origin and Vite has no `/api` proxy. Even with FastAPI running on another port, opening the documented Vite URL leaves the dashboard unable to load metrics. Configure a development proxy or document a working same-origin setup. *Original 13.2.* [frontend/vite.config.ts:15][src-143] · [frontend/src/api/metrics.ts:11][src-144] · [frontend/README.md:9][src-145]

### P2 · Restore the frontend tests for the live dashboard

The dashboard now displays values returned by the metrics API, and chat creates a session and receives its answer in pieces from the backend. A repeatable frontend test can supply known responses and check what the analyst sees. The dashboard test below expects particular dollar and percentage values without providing the response that would produce them.

**Select on GitHub** [frontend/src/pages/DashboardPage.test.tsx#L7-L10](https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/frontend/src/pages/DashboardPage.test.tsx#L7-L10)

```tsx
  expect(screen.getByRole("heading", { name: "Telco revenue assurance" })).toBeInTheDocument();
  expect(screen.getAllByText("$2.4M").length).toBeGreaterThan(0);
  expect(screen.getByText("18.4%")).toBeInTheDocument();
  expect(screen.getByText("6.7%")).toBeInTheDocument();
```

**Review comment**

Two Vitest tests fail on the old $2.4M fixture and placeholder chat copy. Playwright asserts the same removed behavior. Mock the metrics, session, and streamed-turn responses, then assert that their values reach the dashboard and conversation. *Original 15.1.* [frontend/src/pages/DashboardPage.test.tsx:8][src-146] · [frontend/src/components/FloatingChatbot.test.tsx:16][src-147] · [frontend/tests/e2e/demo.spec.ts:8][src-148] · [frontend/tests/e2e/demo.spec.ts:18][src-149] · [frontend/src/api/metrics.ts:11][src-144]

### P2 · Fix the agent tests’ startup fixture

The agent tests replace external services with test doubles so they can exercise conversations locally. Two setup steps happen before a conversation starts. Importing the tool module reads the service URLs, and creating an agent runner normally initializes the data it keeps for each session. The helper below constructs the test runner by hand.

**Select on GitHub** [agent/tests/test_runner.py#L15-L21](https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/agent/tests/test_runner.py#L15-L21)

```python
def _make_runner():
    from agent.runner import AgentRunner

    runner = AgentRunner.__new__(AgentRunner)
    runner._sessions = {}
    runner._client = MagicMock()
    return runner
```

**Review comment**

A clean Python test run fails during agent imports because the HTTP tool URLs are required before the HTTP mocks are installed. Providing dummy URLs exposes a second fixture error. The tests bypass `AgentRunner.__init__` and never create `_real_ids`, so session creation and deletion fail immediately. Set test-local URLs and construct a normally initialized runner with its client mocked. [agent/tools.py:20][src-150] · [agent/tests/test_runner.py:18][src-151] · [agent/runner.py:119][src-152] · [agent/runner.py:125][src-153]

### P2 · Keep the same default namespace for direct Make targets (working tree only)

An OpenShift namespace identifies the project that receives a deployment command. The root Makefile passes its chosen namespace to the component recipes. Someone who later calls a recipe directly relies on the default in `deploy/Makefile` to reach that same project. The PR line below shows the shared default. The local edit changes the direct-call default.

**Select on GitHub** [deploy/Makefile#L6](https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/deploy/Makefile#L6)

```makefile
NAMESPACE ?= telco-revenue-assurance-agent
```

**Local replacement** [deploy/Makefile, line 6](deploy/Makefile#L6)

```makefile
NAMESPACE ?= telco-agent-test
```

**Review comment**

After a root deploy using its default namespace, a direct `make -C deploy` target now acts on `telco-agent-test`. That can put a component in a different project or direct teardown at the wrong project. Keep the shared default and pass the test namespace explicitly for local runs. [Makefile:21][src-154] · [Makefile:68][src-155] · [working tree · deploy/Makefile:6][src-156]

## Verification

An independent GPT-6.2 Sol review at xhigh effort searched for gaps beyond the original comments. Local checks included Helm renders of the default and Make-configured charts, dependency builds on temporary chart copies, Make dry runs, SQL and agent fixtures, and a replay of the churn split on the cached source dataset. With test-local tool URLs, the Python suite reported 9 failures and 21 passes. Vitest reported 2 failures and 1 pass. TypeScript type checking passed. Verification was local. End-to-end behavior on a live OpenShift cluster remains unverified.

[src-2]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/Makefile#L109
[src-4]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/Makefile#L25
[src-5]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/deploy/Makefile#L364
[src-12]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/deploy/Makefile#L330
[src-13]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/deploy/Makefile#L387
[src-17]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/deploy/helm/aws-compatible-storage/values.yaml#L27
[src-19]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/demo/pipelines/starlink_qoe_pipeline.py#L511
[src-20]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/demo/pipelines/starlink_qoe_pipeline.py#L602
[src-21]: deploy/Makefile#L143
[src-32]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/scoring/score.py#L68
[src-33]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/scoring/score.py#L81
[src-34]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/scoring/score.py#L94
[src-35]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/scoring/score.py#L148
[src-36]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/deploy/Makefile#L349
[src-37]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/scoring/score.py#L101
[src-38]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/scoring/score.py#L111
[src-39]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/scoring/score.py#L78
[src-40]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/tools/predictor/client.py#L174
[src-41]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/scoring/score.py#L133
[src-42]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/backend/routes/metrics.py#L30
[src-43]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/frontend/src/components/DashboardMetricsPanel.tsx#L40
[src-44]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/.qs-factory/prds/prd.md#L74
[src-45]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/agent/runner.py#L174
[src-46]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/agent/runner.py#L183
[src-47]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/agent/runner.py#L187
[src-48]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/agent/runner.py#L278
[src-49]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/agent/config.py#L80
[src-50]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/backend/routes/metrics.py#L23
[src-51]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/tools/data-fetch/main.py#L260
[src-52]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/frontend/src/components/DashboardMetricsPanel.tsx#L28
[src-53]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/data-generator/generate.py#L196
[src-54]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/backend/routes/metrics.py#L22
[src-55]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/backend/routes/metrics.py#L86
[src-56]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/backend/routes/metrics.py#L93
[src-57]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/backend/models.py#L22
[src-58]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/backend/tests/test_metrics.py#L35
[src-59]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/backend/tests/test_metrics.py#L88
[src-60]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/data-generator/generate.py#L201
[src-61]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/data-generator/generate.py#L205
[src-62]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/tools/predictor/predictors.py#L405
[src-63]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/.qs-factory/prds/prd.md#L65
[src-64]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/data-generator/generate.py#L553
[src-65]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/data-generator/generate.py#L597
[src-66]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/tools/data-fetch/main.py#L68
[src-67]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/.qs-factory/prds/prd.md#L57
[src-68]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/data-generator/generate.py#L258
[src-69]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/frontend/src/api/metrics.ts#L4
[src-70]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/agent/config.py#L15
[src-71]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/.qs-factory/prds/prd.md#L60
[src-72]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/frontend/src/pages/DashboardPage.tsx#L14
[src-73]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/backend/main.py#L59
[src-74]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/deploy/build/scoring/job.yaml#L4
[src-75]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/.qs-factory/prds/prd.md#L25
[src-76]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/tools/data-fetch/main.py#L293
[src-77]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/tools/data-fetch/main.py#L295
[src-78]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/tools/data-fetch/main.py#L296
[src-79]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/agent/config.py#L147
[src-80]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/tools/data-fetch/main.py#L185
[src-81]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/tools/data-fetch/main.py#L193
[src-82]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/agent/config.py#L119
[src-83]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/deploy/helm/aws-compatible-storage/values.yaml#L9
[src-84]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/deploy/helm/aws-compatible-storage/values.yaml#L13
[src-85]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/deploy/helm/aws-compatible-storage/values.yaml#L16
[src-86]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/Makefile#L38
[src-87]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/tools/predictor/features.py#L126
[src-88]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/backend/routes/chat.py#L15
[src-89]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/backend/routes/chat.py#L22
[src-90]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/deploy/helm/backend/values.yaml#L51
[src-91]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/frontend/nginx/default.conf.template#L2
[src-92]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/deploy/helm/ogx-ai/values.yaml#L39
[src-93]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/deploy/helm/ogx-ai/values.yaml#L208
[src-94]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/.qs-factory/designs/architecture-spec.yaml#L321
[src-95]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/deploy/helm/ogx-ai/templates/configmap.yaml#L29
[src-96]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/deploy/helm/ogx-ai/templates/deployment.yaml#L66
[src-97]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/deploy/Makefile#L266
[src-98]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/Makefile#L85
[src-99]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/README.md#L72
[src-100]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/deploy/helm/ogx-ai/templates/deployment.yaml#L71
[src-101]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/deploy/helm/ogx-ai/templates/configmap.yaml#L31
[src-102]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/Makefile#L60
[src-103]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/demo/pipelines/03-telco-churn-kfp-pipeline.py#L325
[src-104]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/demo/pipelines/01-telco-revass-randomforest-pipeline.py#L392
[src-105]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/demo/pipelines/starlink_qoe_pipeline.py#L598
[src-106]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/demo/scripts/verify_pipelines.py#L52
[src-107]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/deploy/Makefile#L318
[src-108]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/demo/pipelines/03-telco-churn-kfp-pipeline.py#L50
[src-109]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/demo/pipelines/03-telco-churn-kfp-pipeline.py#L56
[src-110]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/demo/pipelines/03-telco-churn-kfp-pipeline.py#L130
[src-111]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/demo/pipelines/starlink_qoe_pipeline.py#L61
[src-112]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/demo/pipelines/starlink_qoe_pipeline.py#L81
[src-113]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/demo/pipelines/starlink_qoe_pipeline.py#L83
[src-114]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/demo/pipelines/03-telco-churn-kfp-pipeline.py#L169
[src-115]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/demo/pipelines/03-telco-churn-kfp-pipeline.py#L243
[src-116]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/tools/predictor/predictors.py#L408
[src-117]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/tools/predictor/predictors.py#L468
[src-118]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/agent/tools.py#L165
[src-119]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/docs/contracts/tools.json#L12
[src-120]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/docs/contracts/tools.json#L95
[src-121]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/agent/tools.py#L134
[src-122]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/agent/runner.py#L53
[src-123]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/agent/config.py#L173
[src-124]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/agent/runner.py#L285
[src-125]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/deploy/DEPLOY_README.md#L34
[src-126]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/deploy/DEPLOY_README.md#L41
[src-127]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/deploy/helm/tools/data-fetch/templates/secret.yaml#L16
[src-128]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/deploy/helm/data-generator/templates/secret.yaml#L16
[src-129]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/deploy/helm/tools/predictor/values.yaml#L3
[src-130]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/deploy/helm/frontend/values.yaml#L67
[src-131]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/deploy/helm/backend/templates/_helpers.tpl#L36
[src-132]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/deploy/helm/backend/templates/deployment.yaml#L36
[src-133]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/deploy/helm/backend/values.yaml#L26
[src-134]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/deploy/Makefile#L278
[src-135]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/deploy/helm/aws-compatible-storage/Chart.lock#L3
[src-136]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/deploy/helm/aws-compatible-storage/Chart.yaml#L10
[src-137]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/deploy/helm/ogx-ai/tests/Makefile#L28
[src-138]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/deploy/helm/ogx-ai/tests/Chart.yaml#L13
[src-139]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/deploy/helm/ogx-ai/tests/Chart.yaml#L23
[src-140]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/deploy/helm/llm-service/Chart.yaml#L18
[src-141]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/deploy/helm/ogx-ai/Chart.yaml#L18
[src-142]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/deploy/helm/pgvector/Chart.yaml#L18
[src-143]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/frontend/vite.config.ts#L15
[src-144]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/frontend/src/api/metrics.ts#L11
[src-145]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/frontend/README.md#L9
[src-146]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/frontend/src/pages/DashboardPage.test.tsx#L8
[src-147]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/frontend/src/components/FloatingChatbot.test.tsx#L16
[src-148]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/frontend/tests/e2e/demo.spec.ts#L8
[src-149]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/frontend/tests/e2e/demo.spec.ts#L18
[src-150]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/agent/tools.py#L20
[src-151]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/agent/tests/test_runner.py#L18
[src-152]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/agent/runner.py#L119
[src-153]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/agent/runner.py#L125
[src-154]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/Makefile#L21
[src-155]: https://github.com/elhadjici/telco-revenue-assurance-agent/blob/e268d22c4ca54a5ce325b93748730350d9f85037/Makefile#L68
[src-156]: deploy/Makefile#L6
