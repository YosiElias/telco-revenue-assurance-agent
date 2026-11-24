from __future__ import annotations

import lzma
from pathlib import Path

import pytest

from telco_data_store.settings import FULL_CHURN_SOURCE, FULL_QOE_SOURCE, FULL_RAFM_SOURCE
from telco_data_store.sources import iter_local_csv, source_signature


def test_full_sources_are_pinned_without_fixture_limits() -> None:
    assert FULL_CHURN_SOURCE.repo_id == "Omer1234567/telco-churn-synthetic"
    assert FULL_CHURN_SOURCE.revision == "69a99a035871d404e76b3d3c241b149bf9f497a8"
    assert FULL_CHURN_SOURCE.filename == "synthetic_customer_data_evenly_distributed.csv"
    assert FULL_QOE_SOURCE.repo_id == "fenar/starlink"
    assert FULL_QOE_SOURCE.revision == "27941f466ccf12a15f91d22b5dd2247806b767d1"
    assert FULL_QOE_SOURCE.filename == "starlink_data.csv"
    assert FULL_RAFM_SOURCE.repo_id == "fenar/revenue_assurance"
    assert FULL_RAFM_SOURCE.revision == "c80ac8cd7a60bbdead8f756bbb2481072cf1b345"
    assert FULL_RAFM_SOURCE.filename == "telecom_revass_data.csv.xz"
    assert source_signature(FULL_CHURN_SOURCE).endswith(
        "synthetic_customer_data_evenly_distributed.csv"
    )


def test_local_csv_rows_preserve_source_payload(tmp_path: Path) -> None:
    path = tmp_path / "source.csv"
    path.write_text("ID,Value\nA,1\nB,2\n", encoding="utf-8")
    rows = list(iter_local_csv(path))
    assert [row.row_number for row in rows] == [1, 2]
    assert rows[1].data == {"ID": "B", "Value": "2"}


def test_csv_xz_source_is_supported(tmp_path: Path) -> None:
    path = tmp_path / "source.csv.xz"
    with lzma.open(path, "wt", encoding="utf-8") as handle:
        handle.write("ID,Value\nA,1\n")
    rows = list(iter_local_csv(path))
    assert len(rows) == 1
    assert rows[0].data == {"ID": "A", "Value": "1"}


def test_missing_source_has_clear_error(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError, match="source file does not exist"):
        list(iter_local_csv(tmp_path / "missing.csv"))
