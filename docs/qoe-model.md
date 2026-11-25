# QoE model contract

`QoePredictor.predict_qoe(customer_ids)` is the stable caller-facing boundary. It accepts customer IDs, fetches each customer's assigned Starlink coordinates and generated season/weather context, converts the typed fields to the configured KServe V2 tensor, and returns one `QoePrediction` per known customer.

The current contract is:

- Model identity: `telco-qoe-starlink`, version `1`.
- Features, in source order: `latitude`, `longitude`, `season`, then `weather`.
- Categorical encoding: winter/spring/summer/autumn as `0/1/2/3`, and clear/cloudy/rain/snow as `0/1/2/3`.
- Tensor: KServe V2 input `INPUTS`, shape `[rows, 4]`, datatype `FP32`.
- Output: KServe V2 output `OUTPUT`; one finite numeric QoE score on the configured `0`–`10` scale.
- Association: each score is returned with the originating `customer_id`, `latitude`, and `longitude`.

The default chart serves the configured Starlink scikit-learn artifact with the KServe MLServer runtime. The model storage URI, identity, endpoint, batching, timeout, and cache limits are chart values. The storage Secret is referenced by annotation and is not committed. Egress is limited to cluster DNS and the configured model-storage CIDRs.

The pinned Starlink training dataset is `fenar/starlink` revision `27941f466ccf12a15f91d22b5dd2247806b767d1`, file `starlink_data.csv`. Before deploying a different artifact, verify its feature order, categorical preprocessing, score scale, and a golden prediction with the actual artifact, then update the model version and chart values together. The cache identity includes customer ID, coordinates, season/weather encodings, model ID/version, and score bounds, so successful entries are invalidated when any of those inputs change.
