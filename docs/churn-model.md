# Churn model contract

`ChurnPredictor.predict_churn(customer_ids)` is the stable caller-facing boundary. It accepts unique customer IDs, fetches each customer's latest billing cycle through `CustomerDataFetcher`, converts domain fields to the configured KServe V2 tensor, and returns a `ChurnPrediction` with `customer_id`, `churn_label`, and `probability`.

The current contract is:

- Model identity: `telco-churn-lightgbm`, version `1`.
- Features, in order: `latest_total_bill_amount`, then `plan_type`.
- Categorical encoding: `prepaid` to `0.0` and `postpaid` to `1.0`.
- Tensor: KServe V2 input `INPUTS`, shape `[rows, 2]`, datatype `FP32`.
- Output: KServe V2 output `OUTPUT`; one positive-class score or a two-class distribution.
- Labels: `>= 0.5` maps to `Will Churn`; otherwise `Will Not Churn`.

The default chart serves the configured LightGBM artifact with the KServe MLServer runtime. The model storage URI, model identity, endpoint, batching, timeout, and cache limits are chart values. The storage secret is referenced by annotation and is not committed. Egress is limited to cluster DNS and the configured model-storage CIDRs.

The pinned churn training dataset is `Omer1234567/telco-churn-synthetic` revision `69a99a035871d404e76b3d3c241b149bf9f497a8`, file `synthetic_customer_data_evenly_distributed.csv`. Before deploying a new artifact, verify its feature order, preprocessing, output mapping, and a golden prediction, then update the model version and chart values together. The cache identity includes customer ID, latest cycle identity, feature values, model ID/version, and output mapping, so successful entries are invalidated when any of those inputs change.
