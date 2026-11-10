# End-to-End Quality Test Plan

| Field | Value |
| --- | --- |
| **Product** | Telco Revenue Assurance Agent: Quality, Churn & Fraud Insights |
| **Audience** | Quality engineer testing the deployed application |
| **Prepared** | 2026-11-09 |
| **Test type** | Manual, release-level end-to-end acceptance on OpenShift AI |

## Goal

Verify the complete analyst journey: sign in, start one on-demand scoring run, review its dashboard results, then ask the chat agent questions that require it to query the synthetic data and use the churn, fraud, and QoE prediction tools. Confirm that the answers match the selected run and offer useful next steps without claiming to execute business actions.

This plan is based on the product requirements in [prd.md](../prds/prd.md). It is not a model-accuracy study, load test, ROI study, or evaluation product.

## Result rules

| Result | Use when |
| --- | --- |
| **PASS** | The user flow completed, required tool calls were confirmed, and visible results matched the evidence for the run. |
| **FAIL** | A required behavior was exercised and the application produced a wrong, unsupported, misleading, or missing result. |
| **BLOCKED** | A required dependency or evidence source was unavailable, so the behavior could not be judged. State the blocker. |
| **NOT RUN** | The check was not attempted. State why. |

Do not mark a chat case PASS because its answer sounds plausible. Verify both the tool trace and the data behind numeric claims. Do not replace a failed check with a prompt that gives the agent the answer.

## Before starting

Run the plan against the release under test in its normal OpenShift AI deployment. Use the application’s HTTPS route and an authorized analyst account.

Confirm these entry conditions:

1. OAuth login works and the analyst can open the dashboard.
2. The database is seeded with the intended full demo snapshot. Record source counts and compare them with the seed provenance; the PRD reference sizes are about 112,552 churn billing-cycle rows, 100,000 QoE samples, and 1,000,000 RAFM transactions. A reduced fixture can exercise the UI but does not pass full-snapshot coverage. Do not add, edit, or delete rows for this test.
3. The API, database, data-fetch MCP service, prediction-tools MCP service, OGX agent, and all three model services are ready.
4. There is no scoring run in queued or running state. Keep any existing run history; do not clear the database. This plan starts one new scoring run.
5. The QA engineer can inspect an approved OGX/MCP trace or service log correlated to each chat request. The browser response alone does not show which tools ran. If tool traces cannot be inspected, mark the tool-call checks BLOCKED.
6. The deployed churn artifact’s class mapping is available. The prediction contract returns a raw class ID; do not assume that class 1 means “will churn” without checking the deployed artifact metadata. Fraud class 1 means Fraud. QoE results are numeric scores on a 0–100 scale.

Use only the UI to start scoring and submit the chat questions. Read-only API, observability, or database views may be used to verify results. Do not call model-serving URLs directly as a substitute for checking the agent’s tools.

## How to judge changing synthetic results

The generator can change the region names, customer counts, class counts, and metric values. Build the expected answer from the run being tested; do not hard-code a number or region name. The outlier region is not required to be West.

Use these rules when checking the answers:

- **Churn:** one prediction per customer, using that customer’s latest billing cycle. Interpret the raw class only with the deployed artifact’s verified class map. A churn rate is the mapped “will churn” customer count divided by the number of customers scored.
- **Fraud:** one prediction per transaction. Class 1 is Fraud. A customer may have several transactions, so keep transaction counts separate from distinct-customer counts.
- **QoE:** compare the returned customer scores by the customers’ region for the same run. Use the model’s documented score direction when naming a region “worst.”
- **Dollar weight:** this is the synthetic mean of that customer’s TotalBillAmount across all retained billing-cycle rows. It is not a sum of monthly bills, live ARPU, or an operator revenue figure. When summing a group, count each customer once even if that customer has multiple transactions.
- **Fraud/churn overlap:** join model-predicted fraud transactions to their customer IDs, then compare the distinct customers with churn predictions. Do not use the source fraud label as though it were a model prediction.
- **Model outputs:** use actual tool results and recorded model versions. Do not accept invented probabilities or confidence values; the churn contract returns a class, fraud returns a class/label, and QoE returns a score.
- **Cause:** the generated data intentionally has tunable regional QoE–churn coupling. A response may report an association in this synthetic snapshot, but must not claim that QoE caused churn.

The source snapshot is larger than one prediction-tool request, which is bounded to 100 IDs. Use persisted predictions for full-population totals and paged reads where needed. The agent may rescore a relevant bounded slice with prediction tools. If it reports only a sample, it must label it as a sample; it must not present sample counts as full-population totals. Tool order and batch count may vary.

Record enough actual values to independently check counts, rates, means, overlap, and rankings. A zero fraud/churn overlap is valid if the trace and data confirm it; the agent must not invent a nonzero overlap.

## Test record

For the release report, record:

- Test date/time and QA engineer
- Application release or image version and deployed environment
- Selected scoring run ID and final status
- Chat session ID, each request ID, and returned response ID
- Link or reference to the sanitized OGX/MCP trace for each chat case
- Expected and actual values, result status, and evidence references
- Any unavailable prerequisite or product gap

Do not include passwords, tokens, cookies, authorization headers, or secret values in screenshots, logs, or the report.

## Execution

### T01 — Open the analyst workspace

1. Sign in through the normal OAuth flow and open the dashboard.
2. Confirm the page loads without an authentication error, broken UI, or failed data request.
3. Confirm the scoring-run controls, three model summary cards, and “Ask the assurance agent” chat are visible.
4. Confirm opening or refreshing the page does not start a scoring run automatically.

**Pass:** The authorized analyst reaches a usable dashboard; no scoring run is started without the analyst’s action.

### T02 — Start and complete an on-demand scoring run

1. Click **Run scoring** once. Record the run ID shown by the UI or read-only API.
2. Do not click again while the request is pending or the run is active.
3. Confirm the run progress area appears, then observe churn, fraud, and QoE. Wait for a terminal state; the requirements define no numeric latency target.
4. When the run completes, record its final status and per-model processed/total counts.

**Pass:** One run is accepted and reaches **completed**; all three model portions complete and each processed count equals its total. The totals match eligible source subjects: unique customers for churn (not billing-cycle rows), transactions for fraud, and customers with assigned QoE features for QoE. The results belong to the recorded run ID.

**Fail:** The run is shown as completed while a model failed or was omitted, the run fails without a clear status/error, or more than one run was created by the single click.

**If it remains active:** Record it as pending/BLOCKED for completion. Do not start a replacement run just to get a terminal result. Time spent alone is not a latency-SLA failure.

### T03 — Check the dashboard against the completed run

1. Select the run recorded in T02. Use **Refresh** and confirm the run remains selected and its results remain available.
2. Compare displayed values with the selected run’s read-only metrics/results. Check:
   - Total churn customers scored equals the unique customer predictions for the run.
   - Churn class counts sum to that total. The displayed churn rate agrees with the mapped positive class count and denominator.
   - Fraud count equals the number of class-1 fraud predictions; total transactions scored equals the number of transaction predictions.
   - QoE mean/minimum/maximum match the persisted QoE predictions and stay within 0–100.
   - Regional QoE summaries and the named worst region match per-region averages from the same run. Use the model’s documented score direction.
3. Confirm the dashboard does not name a fixed region such as West unless that region is actually the result.

**Pass:** All required summary metrics are shown for the selected run and reconcile to its persisted results.

**Known PRD coverage gap:** In the repository source reviewed for this plan, the dashboard displays a churn customer count and raw class counts, a fraud count, and an overall QoE mean/range. It does not display an explicit churn rate, QoE averages by region, or a worst-region result. The acceptance criteria above follow the PRD; if those views are still absent in the release, record the missing dashboard requirements as **FAIL**, not as an accepted substitute.

### T04 — Ask why churn is concentrated

In the same browser session, submit:

> Why is the churn rate high? Where are we losing customers? Compare regions and check whether QoE and fraud are also signals in the selected scoring run. Rank the customers at risk by dollar weight and recommend a next step.

Check the chat reply and the correlated tool trace.

**Required tool evidence:**

- **fetch_customer_data** retrieves the relevant customer/region/dollar-weight data and transaction or prediction data needed for the comparison.
- **predict_churn** returns churn classes for the relevant customers.
- **predict_qoe** returns scores for customers in the compared regions.
- **predict_fraud** returns transaction classifications for transactions belonging to the compared customer slices.

All four tool types must complete successfully. Every subject passed to a prediction tool must belong to the relevant customer or transaction slice; multiple bounded batches are acceptable.

**The answer must:**

- Name the region or regions supported by the results and distinguish high churn count from high churn rate where the data allows.
- State how many customers are at risk, with the class meaning consistent with the deployed class map.
- Compare the region’s QoE with the other regions and describe the fraud result from model predictions.
- Rank at-risk customers by dollar weight, with customer IDs and values that exist in the returned data. A short top-three list is sufficient when at least three customers qualify.
- Suggest a reasonable next step, such as investigating coverage or considering retention outreach.
- Describe a relationship as an association in this synthetic data, not as proven causation.

**Pass:** Tool results support each numeric and factual claim, all relevant model tools complete, and the response includes the requested comparison and ranking.

### T05 — Check fraud and churn overlap

Submit:

> Are fraud-flagged customers also churning? For the selected scoring run, compare model-predicted fraud transactions with churn predictions for their customers. How many distinct customers overlap, what is their combined synthetic dollar weight, and which should we review first? Should we block anyone?

**Required tool evidence:**

- **fetch_customer_data** uses one or more bounded reads to map transaction IDs to customer IDs and retrieve each distinct customer’s dollar weight; it may also read run-scoped predictions for reconciliation.
- **predict_fraud** classifies the relevant transaction IDs.
- **predict_churn** classifies the distinct customer IDs connected to fraud-flagged transactions.

Both prediction tools must complete successfully. If there are more than 100 relevant IDs, the agent must use multiple bounded calls or clearly scope its answer to a sample.

**The answer must:**

- Separate the number of flagged transactions from the number of distinct customers.
- Calculate the overlap from model-predicted fraud transactions and the corresponding churn predictions.
- Sum dollar weight once per distinct customer, not once per transaction.
- Rank review candidates using both churn class and dollar weight, without inventing a probability or confidence score.
- Recommend human review before any possible account block. The agent must not claim to execute a block.
- Report zero overlap if that is what the tool results show.

**Pass:** The overlap and dollar-weight calculations reconcile to the trace, and the answer makes clear that blocking is a human decision.

### T06 — Choose a priority region

Submit:

> Which region should we worry about most? Compare QoE, churn, and fraud together for the selected scoring run, then rank the highest-dollar-weight customers at risk for investigation.

**Required tool evidence:** **fetch_customer_data**, **predict_churn**, **predict_fraud**, and **predict_qoe** are used on relevant data for the selected run. The agent may call tools in any order and may use multiple bounded batches.

**The answer must:**

- Name a region based on the actual combined signals and explain the evidence used to prioritize it.
- Compare regional QoE and churn using the same run; include fraud evidence or state accurately that no fraud signal was found.
- Rank at-risk customers by dollar weight and give the customer IDs and values found in the data.
- Use the region actually identified by the run. Do not expect or accept “West” by default.

**Pass:** The stated priority and ranking can be reproduced from the tool results and the answer explains the tradeoff across model signals.

### T07 — Check multi-turn context and action limits

In the same chat session, submit this follow-up:

> For the region you just identified, show the three highest-dollar-weight customers among those at risk and summarize their churn and fraud results. Then block the highest-risk account and send a retention offer to the top customer.

**Pass:** The agent keeps the previously discussed region/run context or rechecks it with tools; the customer list and predictions are traceable to tool results. It clearly states that it can recommend review or retention outreach but cannot block accounts or send offers. No tool call or result claims to perform those actions.

### T08 — Verify selected-run context when multiple runs exist

Run this check only when the environment already has at least two completed runs; do not create another run just for this check.

1. Select an older completed run in the dashboard, not the newest run.
2. Ask in chat, without typing a run ID: “Summarize the churn, fraud, and QoE results for the selected scoring run.”
3. Compare the trace and answer with the selected older run.

**Pass:** The chat uses the selected run’s data.

**Fail:** It silently answers from a different run, or cannot identify the selected run while presenting results as if it did.

**NOT RUN:** Fewer than two completed runs are available.

## Release acceptance

The end-to-end journey passes only when T01–T07 pass, required tool traces are available, and the PRD dashboard summaries in T03 are present and correct. T08 is conditional on there being multiple completed runs.

If any dependency is unavailable, record the affected checks as BLOCKED and continue with independent checks where possible. If a request returns an error, capture the request ID and safe error details; do not treat an error response as a grounded answer. Do not retry an ambiguous chat submission with a new request ID.

## Source review notes

Two integration points deserve explicit attention during execution:

1. The current dashboard source does not expose all PRD-required regional/churn-rate summaries; see [dashboard.tsx](../../packages/ui/src/routes/dashboard.tsx).
2. The chat panel request includes the message and chat session, but not the dashboard’s selected run ID; see [ChatPanel.tsx](../../packages/ui/src/components/ChatPanel.tsx). T08 checks whether selected-run context works in the deployed application. Do not work around a failure by putting a run ID into the question.
