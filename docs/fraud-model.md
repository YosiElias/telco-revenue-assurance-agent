# Fraud model contract

`FraudPredictor.predict_fraud(customer_ids)` is the stable caller-facing boundary. It accepts customer IDs, fetches their transactions through `CustomerDataFetcher`, converts each transaction to the configured KServe V2 tensor, and returns a `FraudPrediction` keyed by the original `transaction_id` and `customer_id`.

The current contract is:

- Model identity: `telco-fraud-sklearn`, version `1`.
- Features, in source order: `plan_type`, `call_duration`, `data_usage`, `sms_count`, `roaming_indicator`, `mobile_wallet_use`, `cost`, `cellular_location_distance`, `personal_pin_used`, `avg_call_duration`, `avg_data_usage`, and `avg_cost`.
- Categorical and boolean encoding: `prepaid` to `0.0`, `postpaid` to `1.0`, false to `0.0`, and true to `1.0`.
- Tensor: KServe V2 input `INPUTS`, shape `[rows, 12]`, datatype `FP32`.
- Output: KServe V2 output `OUTPUT`; one positive-class score or a two-class distribution.
- Labels: `>= 0.5` maps to `Fraud`; otherwise `Non-Fraud`.

The default chart serves the configured scikit-learn RAFM artifact with the KServe MLServer runtime. The model storage URI, identity, endpoint, batching, timeout, and cache limits are chart values. The storage Secret is referenced by annotation and is not committed. Egress is limited to cluster DNS and the configured model-storage CIDRs.

The pinned RAFM training dataset is `fenar/revenue_assurance` revision `c80ac8cd7a60bbdead8f756bbb2481072cf1b345`, file `telecom_revass_data.csv.xz`. Before deploying a different artifact, verify its feature order, preprocessing, output mapping, and a golden prediction with the actual artifact, then update the model version and chart values together. The cache identity includes transaction ID, customer ID, feature values, model ID/version, and output mapping, so successful entries are invalidated when any of those inputs change.
