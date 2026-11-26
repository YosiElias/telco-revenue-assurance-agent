# TELCO-8 demo checks

The `telco-demo-checks` command runs the same three analyst scenarios against a local fixture endpoint or a deployed OpenShift Route. It reports local and cluster results independently and never mixes the two runs.

## Local fixture

```bash
make demo-checks-fixture
```

The fixture uses an in-memory FastAPI application, three synthetic customers, three transactions, deterministic model labels, and fixture chat answers. It verifies:

- unauthenticated access is rejected;
- the API health path works;
- on-demand scoring completes with exact customer, transaction, and prediction counts;
- churn, fraud, and QoE metrics match the fixture;
- the high-churn answer covers all three model dimensions, affected customers, dollar-weight ordering, and a read-only recommendation;
- the fraud/churn overlap distinguishes overlap, churn-only, and fraud-only customers;
- the priority-region answer uses the fixture-derived QoE region and cross-model evidence.

## OpenShift Route

Set the target and credentials in the environment, then run:

```bash
export TELCO_DEMO_BASE_URL="https://telco-ui-test.apps.example.com"
export TELCO_DEMO_COOKIE="oauth_proxy_cookie_from_an_authenticated_browser_session"
export TELCO_DEMO_LLM_PROFILE="on-cluster"
export TELCO_DEMO_LLM_MODEL_ID="meta-llama/Llama-3.1-8B-Instruct"
export TELCO_HELM_RELEASE="telco"
export TELCO_HELM_NAMESPACE="telco-agent"
make demo-checks-openshift
```

For direct API testing without the OAuth proxy, use `TELCO_DEMO_BEARER_TOKEN` instead of `TELCO_DEMO_COOKIE`. Only one authentication mechanism is needed. A missing cookie, unreachable Route, or missing Helm release is reported as a failed precondition rather than silently skipped.

The live mode checks that the Helm release is deployed, verifies the selected on-cluster or remote LLM value, and then exercises the authenticated Route, PostgreSQL-backed scoring, all three real KServe endpoints through scoring and chat tools, and the configured OGX/vLLM path. Successful model and chat evidence is the runtime proof; the harness does not assume that a response was produced by a particular model without invoking it.

## Fixture-derived expectations

The fixture defaults expect 3 customers, 3 transactions, a 2/3 churn rate, 2 fraud predictions, average QoE 3.0, and priority region `south`. For a Factory deployment seeded with a different known cohort, supply the derived values:

```bash
uv run telco-demo-checks --live \
  --base-url "$TELCO_DEMO_BASE_URL" \
  --cookie "$TELCO_DEMO_COOKIE" \
  --llm-profile on-cluster \
  --llm-model-id meta-llama/Llama-3.1-8B-Instruct \
  --helm-release telco \
  --helm-namespace telco-agent \
  --expectations-json demo-expectations.json
```

The JSON object uses the fields documented by `telco_api.demo_checks.DemoExpectations`:

```json
{
  "customer_count": 3,
  "transaction_count": 3,
  "churn_rate": 0.6666666666666666,
  "fraud_count": 2,
  "average_qoe": 3.0,
  "regions": {"north": [4.0, 2], "south": [1.0, 1]},
  "priority_region": "south",
  "region_customers": ["customer-3"],
  "affected_customers": ["customer-1", "customer-2"],
  "review_order": ["customer-1", "customer-2"],
  "review_weights": [30.0, 10.0],
  "overlap_customers": ["customer-1"],
  "churn_only_customers": ["customer-2"],
  "fraud_only_customers": ["customer-3"],
  "overlap_review_order": ["customer-1", "customer-3", "customer-2"],
  "overlap_review_weights": [30.0, 20.0, 10.0]
}
```

Add `--json-report` for machine-readable CI output. The command exits nonzero when any check fails.
