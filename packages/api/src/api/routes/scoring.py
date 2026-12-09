"""Scoring-run and metrics routes (``api-http``)."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Request

from api import openapi_texts
from api.schemas import (
    Error,
    MetricsSummary,
    ScoringRunCreated,
    ScoringRunDetail,
    ScoringRunSummary,
)
from api.state import get_data_service, get_state
from common.errors import NotFoundError
from data import DataService

router = APIRouter()

_RUN_ID_DESCRIPTION = "Scoring run identifier returned by POST /api/v1/scoring/runs."


def _database_unavailable_response() -> dict[str, object]:
    """Return the 503 response declaration shared by data-backed routes."""
    return {
        "model": Error,
        "description": openapi_texts.DATABASE_UNAVAILABLE_DESCRIPTION,
        "content": {"application/json": {"example": openapi_texts.DATABASE_UNAVAILABLE_EXAMPLE}},
    }


def _internal_error_response() -> dict[str, object]:
    """Return the 500 response declaration shared by every route."""
    return {
        "model": Error,
        "description": openapi_texts.INTERNAL_ERROR_DESCRIPTION,
        "content": {"application/json": {"example": openapi_texts.INTERNAL_ERROR_EXAMPLE}},
    }


@router.get(
    "/api/v1/metrics/summary",
    openapi_extra={"description": openapi_texts.GET_METRICS_SUMMARY_DESCRIPTION},
    responses={
        "200": {
            "description": openapi_texts.GET_METRICS_SUMMARY_200_DESCRIPTION,
            "content": {
                "application/json": {"example": openapi_texts.GET_METRICS_SUMMARY_200_EXAMPLE}
            },
        },
        "503": _database_unavailable_response(),
        "500": _internal_error_response(),
    },
)
async def get_metrics_summary(
    service: DataService = Depends(get_data_service),
) -> MetricsSummary:
    """Dashboard summary metrics from the latest completed run (nulls before)."""
    summary = await service.get_metrics_summary()
    return MetricsSummary.model_validate(summary.model_dump())


@router.post(
    "/api/v1/scoring/runs",
    status_code=202,
    openapi_extra={"description": openapi_texts.CREATE_SCORING_RUN_DESCRIPTION},
    responses={
        "202": {
            "description": openapi_texts.CREATE_SCORING_RUN_202_DESCRIPTION,
            "content": {
                "application/json": {"example": openapi_texts.CREATE_SCORING_RUN_202_EXAMPLE}
            },
        },
        "503": _database_unavailable_response(),
        "500": _internal_error_response(),
    },
)
async def create_scoring_run(request: Request) -> ScoringRunCreated:
    """Enqueue exactly one new scoring run; 202 with the machine-readable id."""
    state = get_state(request)
    async with state.service_factory() as service:
        # The provider commits on clean exit, so the run row is durable
        # before the worker can pick the id up.
        run = await service.create_scoring_run()
    state.scoring.enqueue(run.run_id)
    return ScoringRunCreated(run_id=run.run_id, status="pending", created_at=run.created_at)


@router.get(
    "/api/v1/scoring/runs",
    openapi_extra={"description": openapi_texts.LIST_SCORING_RUNS_DESCRIPTION},
    responses={
        "200": {
            "description": openapi_texts.LIST_SCORING_RUNS_200_DESCRIPTION,
            "content": {
                "application/json": {"example": openapi_texts.LIST_SCORING_RUNS_200_EXAMPLE}
            },
        },
        "503": _database_unavailable_response(),
        "500": _internal_error_response(),
    },
)
async def list_scoring_runs(
    service: DataService = Depends(get_data_service),
) -> list[ScoringRunSummary]:
    """List scoring runs, most recent first."""
    runs = await service.list_scoring_runs()
    # ScoringRunSummary is the one api schema that is a deliberate projection
    # of the 9-field record, so project before validating — the record's
    # detail-only fields are extra-forbidden on the summary model.
    return [
        ScoringRunSummary.model_validate(
            run.model_dump(include={"run_id", "status", "created_at", "finished_at"})
        )
        for run in runs
    ]


@router.get(
    "/api/v1/scoring/runs/{run_id}",
    openapi_extra={"description": openapi_texts.GET_SCORING_RUN_DESCRIPTION},
    responses={
        "200": {
            "description": openapi_texts.GET_SCORING_RUN_200_DESCRIPTION,
            "content": {"application/json": {"example": openapi_texts.GET_SCORING_RUN_200_EXAMPLE}},
        },
        "400": {
            "model": Error,
            "description": openapi_texts.GET_SCORING_RUN_400_DESCRIPTION,
            "content": {"application/json": {"example": openapi_texts.UUID_VALIDATION_EXAMPLE}},
        },
        "404": {
            "model": Error,
            "description": openapi_texts.GET_SCORING_RUN_404_DESCRIPTION,
            "content": {
                "application/json": {"example": openapi_texts.SCORING_RUN_NOT_FOUND_EXAMPLE}
            },
        },
        "503": _database_unavailable_response(),
        "500": _internal_error_response(),
    },
)
async def get_scoring_run(
    run_id: Annotated[UUID, Path(description=_RUN_ID_DESCRIPTION)],
    service: DataService = Depends(get_data_service),
) -> ScoringRunDetail:
    """Poll one scoring run's status and progress."""
    run = await service.get_scoring_run(run_id)
    if run is None:
        raise NotFoundError("Scoring run not found")
    return ScoringRunDetail.model_validate(run.model_dump())
