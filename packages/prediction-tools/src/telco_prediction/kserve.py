from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable, Sequence
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from telco_prediction.errors import InferenceError

type JsonValue = str | int | float | bool | None | list[JsonValue] | dict[str, JsonValue]
type InferenceTransport = Callable[[dict[str, JsonValue]], Awaitable[dict[str, JsonValue]]]


class KServeV2Client:
    def __init__(
        self,
        endpoint: str,
        model_name: str,
        *,
        input_name: str = "INPUTS",
        output_name: str = "OUTPUT",
        timeout_seconds: float = 10.0,
        auth_token: str | None = None,
        transport: InferenceTransport | None = None,
    ):
        self.endpoint = endpoint
        self.model_name = model_name
        self.input_name = input_name
        self.output_name = output_name
        self.timeout_seconds = timeout_seconds
        self.auth_token = auth_token
        self.transport = transport

    async def infer(
        self, inputs: Sequence[Sequence[float]], *, datatype: str = "FP32"
    ) -> list[list[float]]:
        if not inputs:
            return []

        rows = [[float(value) for value in row] for row in inputs]
        row_size = len(rows[0])
        if row_size == 0 or any(len(row) != row_size for row in rows):
            raise InferenceError(
                "inference inputs must be a non-empty rectangular matrix", retryable=False
            )

        payload: dict[str, JsonValue] = {
            "inputs": [
                {
                    "name": self.input_name,
                    "shape": [len(rows), row_size],
                    "datatype": datatype,
                    "data": [value for row in rows for value in row],
                }
            ],
            "outputs": [{"name": self.output_name}],
        }
        response = await self._post(payload)
        output = self._select_output(response)
        return self._parse_output(output, len(rows), datatype)

    async def _post(self, payload: dict[str, JsonValue]) -> dict[str, JsonValue]:
        if self.transport is not None:
            try:
                return await self.transport(payload)
            except InferenceError:
                raise
            except Exception as error:
                raise InferenceError(
                    f"churn inference request failed: {error}", retryable=True
                ) from error
        return await asyncio.to_thread(self._post_sync, payload)

    def _post_sync(self, payload: dict[str, JsonValue]) -> dict[str, JsonValue]:
        request = Request(
            self.endpoint,
            data=json.dumps(payload, separators=(",", ":")).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        if self.auth_token:
            request.add_header("Authorization", f"Bearer {self.auth_token}")

        try:
            with urlopen(request, timeout=self.timeout_seconds) as response:
                body = response.read()
        except HTTPError as error:
            retryable = error.code >= 500
            raise InferenceError(
                f"churn inference returned HTTP {error.code}", retryable=retryable
            ) from error
        except (URLError, TimeoutError) as error:
            raise InferenceError(
                f"churn inference request failed: {error}", retryable=True
            ) from error

        try:
            decoded = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise InferenceError(
                "churn inference returned malformed JSON", retryable=False
            ) from error
        if not isinstance(decoded, dict):
            raise InferenceError(
                "churn inference response must be an object", retryable=False
            )
        return decoded

    def _select_output(self, response: dict[str, JsonValue]) -> dict[str, JsonValue]:
        if response.get("model_name") not in (None, self.model_name):
            raise InferenceError(
                f"churn inference returned model {response.get('model_name')!r}", retryable=False
            )

        outputs = response.get("outputs")
        if not isinstance(outputs, list) or not outputs:
            raise InferenceError("churn inference response has no outputs", retryable=False)
        for output in outputs:
            if not isinstance(output, dict) or output.get("name") != self.output_name:
                continue
            return output
        raise InferenceError(
            f"churn inference response is missing output {self.output_name!r}", retryable=False
        )

    def _parse_output(
        self,
        output: dict[str, JsonValue],
        row_count: int,
        expected_datatype: str,
    ) -> list[list[float]]:
        if output.get("datatype") != expected_datatype:
            raise InferenceError(
                f"churn inference datatype mismatch: expected {expected_datatype!r}, "
                f"received {output.get('datatype')!r}",
                retryable=False,
            )

        shape = output.get("shape")
        data = output.get("data")
        if not isinstance(shape, list) or not isinstance(data, list):
            raise InferenceError("churn inference output shape or data is invalid", retryable=False)
        if len(shape) not in (1, 2) or shape[0] != row_count:
            raise InferenceError(
                f"churn inference output shape {shape!r} does not match {row_count} rows",
                retryable=False,
            )

        output_width = int(shape[1]) if len(shape) == 2 else 1
        if output_width not in (1, 2) or len(data) != row_count * output_width:
            raise InferenceError(
                "churn inference output data does not match its shape", retryable=False
            )

        try:
            values = [float(value) for value in data]
        except (TypeError, ValueError) as error:
            raise InferenceError(
                "churn inference output is not numeric", retryable=False
            ) from error
        if len(shape) == 1:
            return [[value] for value in values]
        return [
            values[index * output_width : (index + 1) * output_width]
            for index in range(row_count)
        ]
