"""Serialization-policy tests for the shared BaseModel."""

from __future__ import annotations

import datetime
from enum import StrEnum

import pydantic
import pytest

from common.models import BaseModel


class Season(StrEnum):
    SUMMER = "Summer"
    WINTER = "Winter"


class Sample(BaseModel):
    CustomerID: str
    run_id: int | None
    when: datetime.datetime
    season: Season


def make_sample() -> Sample:
    return Sample(
        CustomerID="CUST-100234",
        run_id=None,
        when=datetime.datetime(2026, 12, 8, 12, 0, tzinfo=datetime.UTC),
        season=Season.SUMMER,
    )


class TestFieldCasing:
    def test_field_names_are_emitted_verbatim(self) -> None:
        payload = make_sample().model_dump()
        assert "CustomerID" in payload  # source-verbatim, not customer_id
        assert "run_id" in payload  # quickstart-added snake_case


class TestDatetimeFormat:
    def test_datetimes_serialize_as_iso_8601(self) -> None:
        payload = make_sample().model_dump(mode="json")
        assert payload["when"] == "2026-12-08T12:00:00Z"


class TestEnumEncoding:
    def test_enums_serialize_as_their_value(self) -> None:
        payload = make_sample().model_dump(mode="json")
        assert payload["season"] == "Summer"


class TestNullHandling:
    def test_none_is_emitted_not_omitted(self) -> None:
        payload = make_sample().model_dump()
        assert payload["run_id"] is None
        assert "run_id" in make_sample().model_dump(exclude_none=False)


class TestUnknownFields:
    def test_unknown_fields_are_rejected(self) -> None:
        with pytest.raises(pydantic.ValidationError):
            Sample.model_validate(
                {
                    "CustomerID": "CUST-1",
                    "run_id": None,
                    "when": "2026-12-08T12:00:00Z",
                    "season": "Summer",
                    "unexpected": "field",
                }
            )

    def test_missing_required_fields_are_rejected(self) -> None:
        with pytest.raises(pydantic.ValidationError):
            Sample.model_validate({"CustomerID": "CUST-1"})
