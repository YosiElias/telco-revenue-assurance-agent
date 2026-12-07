"""Error hierarchy and envelope tests (contracts/errors.md)."""

from __future__ import annotations

from collections.abc import Callable

import pytest

from common.errors import (
    ErrorCode,
    ErrorDetail,
    ErrorEnvelope,
    InternalError,
    NotFoundError,
    QuickstartError,
    UpstreamDependency,
    UpstreamUnavailableError,
    ValidationError,
    internal_error_envelope,
)

ErrorFactory = Callable[[], QuickstartError]


class TestErrorCodes:
    def test_codes_match_the_frozen_table(self) -> None:
        assert {code.value for code in ErrorCode} == {
            "VALIDATION_ERROR",
            "NOT_FOUND",
            "UPSTREAM_UNAVAILABLE",
            "INTERNAL_ERROR",
        }

    def test_upstream_dependency_fields_match_the_contract(self) -> None:
        assert {dep.value for dep in UpstreamDependency} == {
            "database",
            "ogx",
            "churn-model",
            "fraud-model",
            "qoe-model",
        }


class TestExceptionMapping:
    @pytest.mark.parametrize(
        ("error_factory", "expected_code", "expected_status"),
        [
            (lambda: ValidationError("bad input"), ErrorCode.VALIDATION_ERROR, 400),
            (lambda: NotFoundError("no such run"), ErrorCode.NOT_FOUND, 404),
            (
                lambda: UpstreamUnavailableError(UpstreamDependency.OGX, "connection refused"),
                ErrorCode.UPSTREAM_UNAVAILABLE,
                503,
            ),
            (lambda: InternalError("boom"), ErrorCode.INTERNAL_ERROR, 500),
        ],
    )
    def test_each_type_carries_its_code_and_status(
        self,
        error_factory: ErrorFactory,
        expected_code: ErrorCode,
        expected_status: int,
    ) -> None:
        error = error_factory()
        assert error.code is expected_code
        assert error.http_status == expected_status

    def test_every_subtype_is_a_quickstart_error(self) -> None:
        for error in (
            ValidationError("x"),
            NotFoundError("x"),
            UpstreamUnavailableError(UpstreamDependency.DATABASE, "down"),
            InternalError("x"),
        ):
            assert isinstance(error, QuickstartError)
            assert isinstance(error, Exception)


class TestEnvelope:
    def test_upstream_error_names_the_dependency_in_details(self) -> None:
        error = UpstreamUnavailableError(UpstreamDependency.CHURN_MODEL, "timeout")
        envelope = error.envelope()
        assert envelope.code is ErrorCode.UPSTREAM_UNAVAILABLE
        assert envelope.message == "timeout"
        assert envelope.details == [ErrorDetail(field="churn-model", message="timeout")]

    def test_details_default_to_none(self) -> None:
        envelope = NotFoundError("no such session").envelope()
        assert envelope.details is None

    def test_envelope_serializes_to_the_contract_shape(self) -> None:
        envelope = ErrorEnvelope(
            code=ErrorCode.UPSTREAM_UNAVAILABLE,
            message="OGX unavailable",
            details=[ErrorDetail(field="ogx", message="connection refused")],
        )
        payload = envelope.model_dump(mode="json")
        assert payload == {
            "code": "UPSTREAM_UNAVAILABLE",
            "message": "OGX unavailable",
            "details": [{"field": "ogx", "message": "connection refused"}],
        }

    def test_envelope_round_trips(self) -> None:
        envelope = ErrorEnvelope(code=ErrorCode.NOT_FOUND, message="missing", details=None)
        assert ErrorEnvelope.model_validate(envelope.model_dump()) == envelope

    def test_internal_error_envelope_is_the_fixed_generic_one(self) -> None:
        envelope = internal_error_envelope()
        assert envelope.code is ErrorCode.INTERNAL_ERROR
        assert envelope.message == "Unexpected server error"
        assert envelope.details is None

    def test_validation_error_carries_field_details(self) -> None:
        details = [
            ErrorDetail(field="region", message="unknown filter"),
            ErrorDetail(field="fields", message="unknown projection"),
        ]
        error = ValidationError("unknown names", details=details)
        assert error.envelope().details == details
        assert error.details == list(details)
