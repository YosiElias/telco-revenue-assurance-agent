from __future__ import annotations

import hmac
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from telco_api.schemas import HealthResponse, MetricsResponse, ScoringRunResponse
from telco_api.scoring import ScoringConflictError, ScoringService
from telco_api.settings import ApiSettings, settings_from_env
from telco_data_store.fetch import create_customer_data_fetcher
from telco_prediction.churn import ChurnModelConfig, ChurnPredictor
from telco_prediction.fraud import FraudModelConfig, FraudPredictor
from telco_prediction.kserve import KServeV2Client
from telco_prediction.qoe import QoeModelConfig, QoePredictor

bearer_scheme = HTTPBearer(auto_error=False)


async def require_analyst(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    request: Request,
) -> str:
    settings = request.app.state.settings
    if settings.trust_oauth_proxy:
        forwarded_user = request.headers.get("X-Forwarded-User", "").strip()
        if not forwarded_user:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Valid OpenShift authentication is required",
                headers={"WWW-Authenticate": "Bearer"},
            )
        return forwarded_user

    expected_token = settings.access_token
    supplied_token = credentials.credentials if credentials is not None else ""
    if not supplied_token or not hmac.compare_digest(supplied_token, expected_token):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Valid bearer authentication is required",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return "analyst"


def create_app(
    *,
    settings: ApiSettings | None = None,
    session_factory: async_sessionmaker[AsyncSession] | None = None,
    scoring_service: ScoringService | None = None,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.settings = settings or settings_from_env()
        owns_engine = False
        if app.state.session_factory is None:
            engine = create_async_engine(app.state.settings.database_url)
            app.state.session_factory = async_sessionmaker(engine, expire_on_commit=False)
            app.state.engine = engine
            owns_engine = True
        if app.state.scoring_service is None:
            app.state.scoring_service = build_scoring_service(
                app.state.settings, app.state.session_factory
            )
        yield
        if owns_engine:
            await app.state.engine.dispose()

    app = FastAPI(title="Telco Revenue Assurance API", lifespan=lifespan)
    app.state.session_factory = session_factory
    app.state.scoring_service = scoring_service

    @app.get("/healthz", response_model=HealthResponse)
    async def health() -> HealthResponse:
        return HealthResponse(status="ok")

    @app.post(
        "/api/scoring/runs",
        response_model=ScoringRunResponse,
        status_code=status.HTTP_202_ACCEPTED,
    )
    async def start_scoring(
        _: Annotated[str, Depends(require_analyst)],
        request: Request,
        background_tasks: BackgroundTasks,
    ) -> ScoringRunResponse:
        try:
            run = await request.app.state.scoring_service.start()
        except ScoringConflictError as error:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail=str(error)
            ) from error
        background_tasks.add_task(request.app.state.scoring_service.execute, run.id)
        return run

    @app.get("/api/scoring/runs/latest", response_model=ScoringRunResponse | None)
    async def latest_scoring_run(
        _: Annotated[str, Depends(require_analyst)],
        request: Request,
    ) -> ScoringRunResponse | None:
        return await request.app.state.scoring_service.latest_run()

    @app.get("/api/metrics", response_model=MetricsResponse)
    async def metrics(
        _: Annotated[str, Depends(require_analyst)],
        request: Request,
    ) -> MetricsResponse:
        return await request.app.state.scoring_service.metrics()

    return app


def build_scoring_service(
    settings: ApiSettings, session_factory: async_sessionmaker[AsyncSession]
) -> ScoringService:
    fetcher = create_customer_data_fetcher(session_factory)
    churn_client = KServeV2Client(
        settings.churn_endpoint,
        settings.churn_model_id,
        timeout_seconds=settings.prediction_timeout_seconds,
    )
    fraud_client = KServeV2Client(
        settings.fraud_endpoint,
        settings.fraud_model_id,
        timeout_seconds=settings.prediction_timeout_seconds,
    )
    qoe_client = KServeV2Client(
        settings.qoe_endpoint,
        settings.qoe_model_id,
        timeout_seconds=settings.prediction_timeout_seconds,
    )
    return ScoringService(
        session_factory=session_factory,
        churn_predictor=ChurnPredictor(
            fetcher,
            churn_client,
            config=ChurnModelConfig(batch_size=settings.churn_batch_size),
        ),
        fraud_predictor=FraudPredictor(
            fetcher,
            fraud_client,
            config=FraudModelConfig(batch_size=settings.fraud_batch_size),
        ),
        qoe_predictor=QoePredictor(
            fetcher,
            qoe_client,
            config=QoeModelConfig(batch_size=settings.qoe_batch_size),
        ),
    )


app = create_app()
