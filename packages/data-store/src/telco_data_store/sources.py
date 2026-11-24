from __future__ import annotations

import csv
import lzma
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path

from telco_data_store.settings import DatasetSource


@dataclass(frozen=True)
class RawSourceRow:
    row_number: int
    data: dict[str, str]


def _open_source(path: Path):
    if path.suffix.lower() == ".xz":
        return lzma.open(path, mode="rt", encoding="utf-8", newline="")
    return path.open(encoding="utf-8", newline="")


def iter_local_csv(path: str | Path) -> Iterator[RawSourceRow]:
    source_path = Path(path)
    if not source_path.is_file():
        raise FileNotFoundError(f"source file does not exist: {source_path}")
    with _open_source(source_path) as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None:
            raise ValueError(f"source file has no header: {source_path}")
        for row_number, row in enumerate(reader, start=1):
            yield RawSourceRow(row_number=row_number, data=dict(row))


def resolve_source_path(source: DatasetSource) -> Path:
    if source.profile == "fixture":
        if source.local_path is None:
            raise ValueError("fixture source requires local_path")
        return source.local_path
    try:
        from huggingface_hub import hf_hub_download
    except ImportError as error:
        raise RuntimeError("huggingface-hub is required for full source profiles") from error
    if not source.repo_id or not source.revision or not source.filename:
        raise ValueError("full source requires repo_id, revision, and filename")
    return Path(
        hf_hub_download(
            repo_id=source.repo_id,
            revision=source.revision,
            filename=source.filename,
            repo_type="dataset",
        )
    )


def iter_source_rows(source: DatasetSource) -> Iterator[RawSourceRow]:
    yield from iter_local_csv(resolve_source_path(source))


def normalize_key(key: str) -> str:
    return key.strip().replace(" ", "_").replace("-", "_").casefold()


class SourceRecord:
    def __init__(self, row: RawSourceRow):
        self.row = row
        self.values = {normalize_key(key): value for key, value in row.data.items()}

    def get(self, *names: str) -> str | None:
        for name in names:
            value = self.values.get(normalize_key(name))
            if value is not None and value.strip() != "":
                return value
        return None


def field_value(record: Mapping[str, str], *names: str) -> str | None:
    normalized = {normalize_key(key): value for key, value in record.items()}
    for name in names:
        value = normalized.get(normalize_key(name))
        if value is not None and value.strip() != "":
            return value
    return None


def source_signature(source: DatasetSource) -> str:
    if source.profile == "fixture":
        return f"fixture:{source.local_path.resolve() if source.local_path else ''}"
    return f"{source.repo_id}@{source.revision}:{source.filename}"
