"""The FastAPI app factory: lifespan, route registration, OpenAPI identity.

Served-document identity (``contracts/openapi.yaml`` ``info.description``):
the document generated from the routes and Pydantic models must be
shape-identical to the frozen contract. FastAPI attaches framework noise the
contract does not carry, plus two lossy steps:

- auto-generated 422 responses (validation failures are 400 here) together
  with the ``HTTPValidationError``/``ValidationError`` component schemas;
- a ``summary`` on every operation and ``title`` on every schema object;
- ``additionalProperties`` keys on model schemas (runtime models still
  reject unknown fields) and the parameter description duplicated inside
  parameter schemas (the contract carries it on the parameter);
- single-member ``Literal`` value sets collapsed to a ``const`` key (the
  contract spells them as one-element ``enum`` lists);
- the route ``description`` parameter and docstrings are ``.strip()``ed,
  dropping the contract texts' trailing newlines — the exact texts ride in
  through ``openapi_extra``/``json_schema_extra``, which merge verbatim;
- examples serialized with ``exclude_none``, which drops null-valued keys
  inside them — the decorator-declared examples are re-attached verbatim.

:func:`_normalize_openapi_document` removes exactly that noise and never
invents content; ``tests/test_openapi_contract.py`` fails on any drift.
"""

from __future__ import annotations

import copy
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from typing import Any, cast

from fastapi import FastAPI
from fastapi.openapi.utils import get_openapi
from fastapi.routing import APIRoute, iter_route_contexts
from starlette.routing import BaseRoute

from api import openapi_texts
from api.agent.llm_client import LLMBackend, LLMClient, OGXHealthProbe, OGXProber
from api.agent.tools import DataServiceFactory, ToolRegistry
from api.config import ApiSettings
from api.errors import register_exception_handlers
from api.routes import chat, health, scoring
from api.scoring.runner import ScoringQueue, ScoringRunner
from api.state import AppState, build_real_service_factory
from common.clock import Clock, SystemClock
from common.http import create_async_client
from common.logging import configure_logging
from data import DatabaseManager, DatabaseSettings, get_database_manager
from predictions import (
    ChurnPrediction,
    FraudPrediction,
    PredictionTools,
    QoePrediction,
    predict_churn,
    predict_fraud,
    predict_qoe,
    start_prediction_clients,
    stop_prediction_clients,
)

#: How long startup waits for the Alembic head to match before serving.
MIGRATION_WAIT_SECONDS = 30.0

#: The bounded OGX health probe timeout.
OGX_PROBE_TIMEOUT_SECONDS = 3.0


class ModulePredictionTools:
    """The real tools: the prediction package's functions as a protocol object."""

    async def predict_churn(self, customer_ids: list[str]) -> list[ChurnPrediction]:
        """Delegate to the package function."""
        return await predict_churn(customer_ids)

    async def predict_fraud(self, transaction_ids: list[int]) -> list[FraudPrediction]:
        """Delegate to the package function."""
        return await predict_fraud(transaction_ids)

    async def predict_qoe(self, customer_ids: list[str]) -> list[QoePrediction]:
        """Delegate to the package function."""
        return await predict_qoe(customer_ids)


def create_app(
    *,
    settings: ApiSettings | None = None,
    llm_client: LLMBackend | None = None,
    prediction_tools: PredictionTools | None = None,
    service_factory: DataServiceFactory | None = None,
    ogx_probe: OGXHealthProbe | None = None,
    clock: Clock | None = None,
) -> FastAPI:
    """Build the backend app (run with ``uvicorn api.main:create_app --factory``).

    Every dependency has a real default built from ``settings`` (validated at
    startup, never at import); tests and the shipped fake inject doubles.
    Providing ``service_factory``/``prediction_tools`` switches the
    corresponding lifespan-managed service to the injected one.
    """
    resolved_settings = settings if settings is not None else ApiSettings()
    resolved_clock = clock if clock is not None else SystemClock()
    owns_data_engine = service_factory is None
    owns_prediction_clients = prediction_tools is None
    if service_factory is None:
        service_factory = build_real_service_factory()
    resolved_tools = prediction_tools if prediction_tools is not None else ModulePredictionTools()
    resolved_llm = (
        llm_client if llm_client is not None else LLMClient.from_settings(resolved_settings)
    )
    if ogx_probe is None:
        ogx_probe = OGXProber(
            client=create_async_client(timeout_seconds=OGX_PROBE_TIMEOUT_SECONDS),
            base_url=resolved_settings.ogx_base_url,
        )
    registry = ToolRegistry(
        prediction_tools=resolved_tools,
        data_service_factory=service_factory,
        clock=resolved_clock,
        max_rows=resolved_settings.tool_result_max_rows,
        max_chars=resolved_settings.tool_result_max_chars,
    )
    runner = ScoringRunner(
        service_factory=service_factory,
        prediction_tools=resolved_tools,
        batch_size=resolved_settings.scoring_batch_size,
    )
    queue = ScoringQueue(runner=runner)
    state = AppState(
        settings=resolved_settings,
        llm=resolved_llm,
        tools=registry,
        scoring=queue,
        ogx_probe=ogx_probe,
        service_factory=service_factory,
        clock=resolved_clock,
        owns_data_engine=owns_data_engine,
        owns_prediction_clients=owns_prediction_clients,
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        """Start data engine, prediction clients, worker; reverse on shutdown."""
        configure_logging()
        manager: DatabaseManager | None = None
        if state.owns_data_engine:
            manager = get_database_manager()
            await manager.wait_for_migration(
                DatabaseSettings().expected_migration_version, MIGRATION_WAIT_SECONDS
            )
        if state.owns_prediction_clients:
            await start_prediction_clients()
        await state.scoring.start()
        yield
        await state.scoring.stop()
        if state.owns_prediction_clients:
            await stop_prediction_clients()
        if manager is not None:
            await manager.dispose()
        if isinstance(state.llm, LLMClient):
            await state.llm.aclose()
        await state.ogx_probe.aclose()

    app = FastAPI(
        title="Telco Revenue Assurance Agent API",
        version="1.0.0",
        description=openapi_texts.INFO_DESCRIPTION,
        lifespan=lifespan,
        generate_unique_id_function=_operation_id,
    )
    app.state.api_state = state
    register_exception_handlers(app)
    app.include_router(health.router)
    app.include_router(scoring.router)
    app.include_router(chat.router)
    _install_openapi(app)
    return app


def _operation_id(route: APIRoute) -> str:
    """Operation ids are the route function names (the contract's identity rule)."""
    return route.name


def _install_openapi(app: FastAPI) -> None:
    """Serve the normalized, contract-identical OpenAPI document."""

    def openapi() -> dict[str, Any]:
        if app.openapi_schema is not None:
            return app.openapi_schema
        document = get_openapi(
            title=app.title,
            version=app.version,
            description=app.description,
            routes=app.routes,
        )
        _normalize_openapi_document(document, app.routes)
        app.openapi_schema = document
        return document

    app.openapi = openapi  # type: ignore[method-assign]


# -- OpenAPI normalization (identity rules; removes framework noise only) --------


def _normalize_openapi_document(document: dict[str, Any], routes: Sequence[BaseRoute]) -> None:
    """Strip FastAPI-added noise and re-attach the declared examples."""
    for path_item in document.get("paths", {}).values():
        for operation in _operations(path_item):
            operation.pop("summary", None)
            operation.get("responses", {}).pop("422", None)
            for parameter in operation.get("parameters", []):
                parameter_schema = parameter.get("schema", {})
                parameter_schema.pop("description", None)
                _normalize_schema(parameter_schema)
            for response in operation.get("responses", {}).values():
                for media in response.get("content", {}).values():
                    _normalize_schema(media.get("schema", {}))
    schemas = document.get("components", {}).get("schemas", {})
    for auto_name in ("HTTPValidationError", "ValidationError"):
        schemas.pop(auto_name, None)
    for schema in schemas.values():
        _normalize_schema(schema)
    _attach_declared_examples(document, routes)


def _operations(path_item: dict[str, Any]) -> list[dict[str, Any]]:
    """Return the operation dicts of one path item."""
    return [item for item in path_item.values() if isinstance(item, dict) and "operationId" in item]


def _normalize_schema(schema: dict[str, Any]) -> None:
    """Drop title/additionalProperties keys, recursing into the schema."""
    schema.pop("title", None)
    schema.pop("additionalProperties", None)
    _expand_const_to_enum(schema)
    for key, value in schema.items():
        if key == "properties" and isinstance(value, dict):
            for property_schema in value.values():
                if isinstance(property_schema, dict):
                    _normalize_schema(property_schema)
        elif isinstance(value, dict):
            _normalize_schema(value)
        elif isinstance(value, list):
            for item in value:
                if isinstance(item, dict):
                    _normalize_schema(item)


#: The JSON Schema type of a const value (single-member value sets).
_CONST_JSON_TYPES: dict[type[object], str] = {
    str: "string",
    int: "integer",
    float: "number",
    bool: "boolean",
}


def _expand_const_to_enum(schema: dict[str, Any]) -> None:
    """Re-encode Pydantic's ``const`` as the contract's one-element enum list.

    Pydantic collapses single-member ``Literal`` value sets to a ``const``
    key; the frozen contract encodes them as ``enum: [<value>]`` with the
    member's type — the same constraint in the contract's spelling.
    """
    value = schema.get("const")
    if value is None or "enum" in schema:
        return
    json_type = _CONST_JSON_TYPES.get(type(value))
    if json_type is None:
        return
    del schema["const"]
    schema["enum"] = [value]
    schema["type"] = json_type


def _attach_declared_examples(document: dict[str, Any], routes: Sequence[BaseRoute]) -> None:
    """Re-attach the decorator-declared response/request examples verbatim."""
    for route_context in iter_route_contexts(routes):
        route = route_context.original_route
        if not isinstance(route, APIRoute):
            continue
        path_item = document.get("paths", {}).get(route.path_format)
        if not isinstance(path_item, dict):
            continue
        for method in route.methods or ():
            operation = path_item.get(method.lower())
            if not isinstance(operation, dict):
                continue
            _reattach_response_examples(cast("dict[str, Any]", route.responses), operation)
            _reattach_request_example(route.openapi_extra or {}, operation)


def _reattach_response_examples(declared: dict[str, Any], operation: dict[str, Any]) -> None:
    """Copy each declared response example over the serialized one."""
    responses = operation.get("responses", {})
    for status, declared_response in declared.items():
        media = declared_response.get("content", {}).get("application/json", {})
        if "example" not in media:
            continue
        served = responses.get(str(status), {})
        served_media = served.get("content", {}).get("application/json", {})
        if served_media:
            served_media["example"] = copy.deepcopy(media["example"])


def _reattach_request_example(extra: dict[str, Any], operation: dict[str, Any]) -> None:
    """Copy the declared request-body example over the serialized one."""
    media = extra.get("requestBody", {}).get("content", {}).get("application/json", {})
    if "example" not in media:
        return
    served = operation.get("requestBody", {}).get("content", {}).get("application/json", {})
    if served:
        served["example"] = copy.deepcopy(media["example"])
