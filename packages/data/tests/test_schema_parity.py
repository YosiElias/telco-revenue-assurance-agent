"""Schema parity (ac-1): ORM models, contracts/schema.sql, Alembic chain.

Three independent sources of the schema are normalized into one structural
form and compared pairwise:

1. ``contracts/schema.sql`` — the frozen store-schema contract, parsed with
   a strict DDL parser that fails on anything it does not understand;
2. the ORM models, compiled to PostgreSQL DDL from the single ``Base``;
3. the Alembic chain's head, emitted as offline (``--sql``) PostgreSQL DDL.

On top of the pairwise comparison, the chain is executed against a scratch
sqlite database and an autogenerate diff against the ORM metadata must be
empty — the drift check the pinned approach ships in CI. A second ``Base``
anywhere, or a migration that drifted from the models, empties or breaks
one of these assertions.
"""

from __future__ import annotations

import contextlib
import io
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from pathlib import Path

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from conftest import ALEMBIC_DIR
from sqlalchemy import Dialect, create_engine
from sqlalchemy.schema import CreateIndex, CreateTable

from data.models import Base

CONTRACT_SCHEMA = Path(__file__).resolve().parents[3] / "contracts" / "schema.sql"

MODIFIER_KEYWORDS = frozenset(
    {"NOT", "NULL", "DEFAULT", "GENERATED", "PRIMARY", "UNIQUE", "CHECK", "REFERENCES"}
)

# Statements that are expected around the DDL but are not part of the schema.
NON_SCHEMA_PREFIXES = (
    "BEGIN",
    "COMMIT",
    "CREATE TABLE alembic_version",
    "INSERT INTO alembic_version",
    "UPDATE alembic_version",
)


@dataclass(frozen=True)
class ColumnSpec:
    type: str
    nullable: bool
    default: str | None
    identity: bool


@dataclass(frozen=True)
class TableSpec:
    columns: tuple[tuple[str, ColumnSpec], ...]
    pk: frozenset[str]
    uniques: frozenset[tuple[str | None, tuple[str, ...]]]
    checks: frozenset[tuple[str | None, str]]
    fks: frozenset[tuple[tuple[str, ...], str, tuple[str, ...], str | None]]


@dataclass(frozen=True)
class SchemaSpec:
    tables: dict[str, TableSpec]
    indexes: dict[str, tuple[str, tuple[str, ...]]]


def _unquote(identifier: str) -> str:
    return identifier.strip('"')


def _normalize_group(group: str) -> str:
    """Canonicalize a parenthesized group: single spaces, tight commas."""
    inner = re.sub(r"\s+", " ", group[1:-1].strip())
    inner = re.sub(r"\s*,\s*", ",", inner)
    return f"({inner})"


def _tokens(text: str) -> list[str]:
    """Whitespace-split tokens; parenthesized groups stay single tokens."""
    tokens: list[str] = []
    index = 0
    while index < len(text):
        char = text[index]
        if char.isspace():
            index += 1
        elif char == "(":
            depth = 0
            end = index
            while end < len(text):
                if text[end] == "(":
                    depth += 1
                elif text[end] == ")":
                    depth -= 1
                    if depth == 0:
                        break
                end += 1
            if depth != 0:
                raise AssertionError(f"unbalanced parentheses: {text[:60]!r}")
            tokens.append(_normalize_group(text[index : end + 1]))
            index = end + 1
        else:
            end = index
            while end < len(text) and not text[end].isspace() and text[end] != "(":
                end += 1
            tokens.append(text[index:end])
            index = end
    return tokens


def _join_expression(parts: list[str]) -> str:
    """Join default-expression tokens ('now' '()' -> 'now()')."""
    expression = ""
    for part in parts:
        if not expression:
            expression = part
        elif part.startswith("("):
            expression += part
        else:
            expression += f" {part}"
    return expression


def _columns(group: str) -> tuple[str, ...]:
    return tuple(_unquote(part) for part in group[1:-1].split(","))


def _statements(ddl_text: str) -> Iterator[str]:
    # Comment lines go first: they may contain semicolons, which would
    # otherwise split a comment into fragments that look like statements.
    without_comments = "\n".join(
        line for line in ddl_text.splitlines() if not line.lstrip().startswith("--")
    )
    for raw in without_comments.split(";"):
        collapsed = re.sub(r"\s+", " ", raw).strip()
        if collapsed:
            yield collapsed


def _split_top_level(text: str) -> list[str]:
    parts: list[str] = []
    current: list[str] = []
    depth = 0
    for char in text:
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
        if char == "," and depth == 0:
            parts.append("".join(current).strip())
            current = []
        else:
            current.append(char)
    tail = "".join(current).strip()
    if tail:
        parts.append(tail)
    return parts


def _parse_column(  # noqa: C901 — one branch per DDL modifier, by design
    name: str, tokens: list[str]
) -> tuple[
    ColumnSpec,
    tuple[str, ...],
    frozenset[str],
    frozenset[tuple[tuple[str, ...], str, tuple[str, ...], str | None]],
]:
    """Parse a column definition; return spec + inline pk/check/fk parts."""
    index = 1
    type_parts: list[str] = []
    while index < len(tokens) and tokens[index].upper() not in MODIFIER_KEYWORDS:
        type_parts.append(tokens[index])
        index += 1
    column_type = " ".join(type_parts).upper()
    if column_type == "TIMESTAMPTZ":
        column_type = "TIMESTAMP WITH TIME ZONE"
    if not column_type:
        raise AssertionError(f"column {name!r} has no type: {tokens!r}")

    nullable = True
    default: str | None = None
    identity = False
    inline_pk: tuple[str, ...] = ()
    inline_checks: frozenset[str] = frozenset()
    inline_fks: frozenset[tuple[tuple[str, ...], str, tuple[str, ...], str | None]] = frozenset()

    while index < len(tokens):
        token = tokens[index]
        if token == "NOT":
            if tokens[index + 1] != "NULL":
                raise AssertionError(f"unexpected NOT {tokens[index + 1]!r} on {name!r}")
            nullable = False
            index += 2
        elif token == "NULL":
            nullable = False
            index += 1
        elif token == "DEFAULT":
            index += 1
            parts: list[str] = []
            while index < len(tokens) and tokens[index].upper() not in MODIFIER_KEYWORDS:
                parts.append(tokens[index])
                index += 1
            default = _join_expression(parts)
        elif token == "GENERATED":
            if tokens[index + 1 : index + 4] != ["ALWAYS", "AS", "IDENTITY"]:
                raise AssertionError(f"unexpected GENERATED form on {name!r}: {tokens!r}")
            identity = True
            index += 4
        elif token == "PRIMARY":
            if tokens[index + 1] != "KEY":
                raise AssertionError(f"unexpected PRIMARY {tokens[index + 1]!r} on {name!r}")
            inline_pk = (name,)
            index += 2
        elif token == "UNIQUE":
            # No bare column UNIQUE appears in this schema; stay strict.
            raise AssertionError(f"unexpected bare UNIQUE on column {name!r}")
        elif token == "CHECK":
            inline_checks = frozenset({tokens[index + 1]})
            index += 2
        elif token == "REFERENCES":
            ref_table = _unquote(tokens[index + 1])
            ref_columns = _columns(tokens[index + 2])
            index += 3
            on_delete = None
            if index < len(tokens) and tokens[index] == "ON":
                if tokens[index + 1 : index + 3] != ["DELETE", "CASCADE"]:
                    raise AssertionError(f"unexpected ON DELETE form on {name!r}: {tokens!r}")
                on_delete = "CASCADE"
                index += 3
            inline_fks = frozenset({((name,), ref_table, ref_columns, on_delete)})
        else:
            raise AssertionError(f"unexpected token {token!r} on column {name!r}")
    return (
        ColumnSpec(type=column_type, nullable=nullable, default=default, identity=identity),
        inline_pk,
        inline_checks,
        inline_fks,
    )


def _parse_create_table(  # noqa: C901 — one branch per table-part kind
    statement: str,
) -> tuple[str, TableSpec]:
    match = re.fullmatch(r"CREATE TABLE (\S+) \((.*)\)", statement)
    if match is None:
        raise AssertionError(f"unparseable CREATE TABLE: {statement[:100]!r}")
    table_name = _unquote(match.group(1))
    columns: list[tuple[str, ColumnSpec]] = []
    pk: set[str] = set()
    uniques: set[tuple[str | None, tuple[str, ...]]] = set()
    checks: set[tuple[str | None, str]] = set()
    fks: set[tuple[tuple[str, ...], str, tuple[str, ...], str | None]] = set()

    for part in _split_top_level(match.group(2)):
        tokens = _tokens(part)
        head = tokens[0]
        if head == "PRIMARY":
            pk.update(_columns(tokens[2]))
        elif head == "UNIQUE":
            uniques.add((None, _columns(tokens[1])))
        elif head == "CHECK":
            checks.add((None, tokens[1]))
        elif head == "FOREIGN":
            # FOREIGN KEY (cols) REFERENCES tbl (cols) [ON DELETE CASCADE]
            columns_ = _columns(tokens[2])
            ref_table = _unquote(tokens[4])
            ref_columns = _columns(tokens[5])
            on_delete = None
            if len(tokens) > 6 and tokens[6] == "ON":
                on_delete = "CASCADE"
            fks.add((columns_, ref_table, ref_columns, on_delete))
        elif head == "CONSTRAINT":
            constraint_name = _unquote(tokens[1])
            kind = tokens[2]
            if kind == "UNIQUE":
                uniques.add((constraint_name, _columns(tokens[3])))
            elif kind == "CHECK":
                checks.add((constraint_name, tokens[3]))
            elif kind == "PRIMARY":
                pk.update(_columns(tokens[4]))
            else:
                raise AssertionError(f"unsupported CONSTRAINT {kind!r} in {table_name!r}")
        else:
            name = _unquote(head)
            spec, inline_pk, inline_checks, inline_fks = _parse_column(name, tokens)
            columns.append((name, spec))
            if inline_pk:
                pk.update(inline_pk)
            checks.update((None, expr) for expr in inline_checks)
            fks.update(inline_fks)

    # A primary key implies NOT NULL regardless of whether the DDL spells it.
    normalized = tuple(
        (name, spec if (name not in pk or not spec.nullable) else _replace_nullable(spec))
        for name, spec in columns
    )
    return table_name, TableSpec(
        columns=normalized,
        pk=frozenset(pk),
        uniques=frozenset(uniques),
        checks=frozenset(checks),
        fks=frozenset(fks),
    )


def _replace_nullable(spec: ColumnSpec) -> ColumnSpec:
    return ColumnSpec(type=spec.type, nullable=False, default=spec.default, identity=spec.identity)


def parse_ddl(ddl_text: str) -> SchemaSpec:
    """Normalize DDL text into a structural, order-aware schema spec."""
    tables: dict[str, TableSpec] = {}
    indexes: dict[str, tuple[str, tuple[str, ...]]] = {}
    for statement in _statements(ddl_text):
        if any(statement.startswith(prefix) for prefix in NON_SCHEMA_PREFIXES):
            continue
        if statement.startswith("CREATE TABLE "):
            name, spec = _parse_create_table(statement)
            tables[name] = spec
        elif statement.startswith("CREATE INDEX "):
            match = re.fullmatch(r"CREATE INDEX (\S+) ON (\S+) \((.*)\)", statement)
            if match is None:
                raise AssertionError(f"unparseable CREATE INDEX: {statement[:100]!r}")
            index_name = _unquote(match.group(1))
            indexes[index_name] = (
                _unquote(match.group(2)),
                tuple(_unquote(col.strip()) for col in match.group(3).split(",")),
            )
        elif statement.startswith("ALTER TABLE "):
            _apply_alter(tables, indexes, statement)
        else:
            raise AssertionError(f"unexpected statement: {statement[:100]!r}")
    return SchemaSpec(tables=tables, indexes=indexes)


def _apply_alter(
    tables: dict[str, TableSpec],
    indexes: dict[str, tuple[str, tuple[str, ...]]],
    statement: str,
) -> None:
    """Fold one ``ALTER TABLE`` statement into the parsed spec (in place).

    Revisions after 001 evolve the schema through ALTERs, so the chain's
    offline DDL interleaves them with 001's CREATE TABLEs. Exactly the forms
    Alembic emits on PostgreSQL are understood — ADD COLUMN (with the same
    column-modifier grammar as CREATE TABLE), ALTER COLUMN ... DROP DEFAULT,
    and RENAME ... TO ... (a column rename, applied in place and rewritten
    inside the table's check expressions and unique/index column lists).
    Anything else fails loudly, like the rest of the parser.
    """
    tokens = _tokens(statement)
    table = _unquote(tokens[2])
    if tokens[:2] != ["ALTER", "TABLE"] or table not in tables:
        raise AssertionError(f"unparseable ALTER: {statement[:100]!r}")
    rest = tokens[3:]
    if rest[:2] == ["ADD", "COLUMN"]:
        name = _unquote(rest[2])
        if name in dict(tables[table].columns):
            raise AssertionError(f"duplicate ADD COLUMN {name!r} on {table!r}")
        spec, _inline_pk, inline_checks, _inline_fks = _parse_column(name, rest[2:])
        tables[table] = replace(
            tables[table],
            columns=(*tables[table].columns, (name, spec)),
            checks=tables[table].checks | frozenset((None, expr) for expr in inline_checks),
        )
    elif rest[:2] == ["ALTER", "COLUMN"] and rest[3:] == ["DROP", "DEFAULT"]:
        name = _unquote(rest[2])
        if name not in dict(tables[table].columns):
            raise AssertionError(f"ALTER of unknown column {name!r} on {table!r}")
        tables[table] = replace(
            tables[table],
            columns=tuple(
                (column_name, spec if column_name != name else replace(spec, default=None))
                for column_name, spec in tables[table].columns
            ),
        )
    elif len(rest) == 4 and rest[0] == "RENAME" and rest[2] == "TO":
        _rename_column(tables, indexes, table, _unquote(rest[1]), _unquote(rest[3]))
    else:
        raise AssertionError(f"unsupported ALTER form: {statement[:100]!r}")


def _rename_column(
    tables: dict[str, TableSpec],
    indexes: dict[str, tuple[str, tuple[str, ...]]],
    table: str,
    old_name: str,
    new_name: str,
) -> None:
    """Rename one column in place, rewriting everywhere the spec names it."""
    spec = tables[table]
    if old_name not in dict(spec.columns):
        raise AssertionError(f"RENAME of unknown column {old_name!r} on {table!r}")

    def renamed(name: str) -> str:
        return new_name if name == old_name else name

    tables[table] = replace(
        spec,
        columns=tuple((renamed(name), column) for name, column in spec.columns),
        checks=frozenset(
            (name, expr.replace(f'"{old_name}"', f'"{new_name}"')) for name, expr in spec.checks
        ),
        uniques=frozenset(
            (name, tuple(renamed(column) for column in columns)) for name, columns in spec.uniques
        ),
    )
    for index_name, (index_table, columns) in indexes.items():
        if index_table == table:
            indexes[index_name] = (index_table, tuple(renamed(column) for column in columns))


def _schema_sql_ddl() -> str:
    return CONTRACT_SCHEMA.read_text(encoding="utf-8")


def _pg_dialect() -> Dialect:
    """A PostgreSQL dialect (psycopg2) without connecting anywhere.

    Taken from an engine (typed path) rather than calling the dialect class,
    whose ``__init__`` is untyped in SQLAlchemy's bundled stubs.
    """
    return create_engine("postgresql+psycopg2://app@localhost/db").dialect


def _orm_ddl() -> str:
    dialect = _pg_dialect()
    chunks: list[str] = []
    for table in Base.metadata.sorted_tables:
        chunks.append(f"{CreateTable(table).compile(dialect=dialect)};")
        for index in sorted(table.indexes, key=lambda idx: str(idx.name)):
            chunks.append(f"{CreateIndex(index).compile(dialect=dialect)};")
    return "\n".join(chunks)


def _alembic_offline_ddl() -> str:
    config = Config()
    config.set_main_option("script_location", str(ALEMBIC_DIR))
    config.set_main_option("sqlalchemy.url", "postgresql+psycopg2://app:pw@localhost:5432/db")
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        command.upgrade(config, "head", sql=True)
    return buffer.getvalue()


class TestSchemaParity:
    def test_orm_models_match_the_frozen_schema_sql(self) -> None:
        assert parse_ddl(_orm_ddl()) == parse_ddl(_schema_sql_ddl())

    def test_alembic_chain_matches_the_frozen_schema_sql(self) -> None:
        assert parse_ddl(_alembic_offline_ddl()) == parse_ddl(_schema_sql_ddl())

    def test_orm_models_match_the_alembic_chain(self) -> None:
        assert parse_ddl(_orm_ddl()) == parse_ddl(_alembic_offline_ddl())


class TestAutogenerateDrift:
    def test_head_autogenerates_an_empty_diff_on_a_scratch_database(
        self, run_migrations: Callable[[Path], None], tmp_path: Path
    ) -> None:
        db_path = tmp_path / "scratch.db"
        run_migrations(db_path)
        engine = create_engine(f"sqlite:///{db_path}")
        try:
            with engine.connect() as connection:
                context = MigrationContext.configure(connection)
                diff = compare_metadata(context, Base.metadata)
        finally:
            engine.dispose()
        assert diff == []

    def test_head_version_stamp_is_the_expected_default(
        self, run_migrations: Callable[[Path], None], tmp_path: Path
    ) -> None:
        db_path = tmp_path / "scratch.db"
        run_migrations(db_path)
        engine = create_engine(f"sqlite:///{db_path}")
        try:
            with engine.connect() as connection:
                version = connection.exec_driver_sql(
                    "SELECT version_num FROM alembic_version"
                ).scalar_one()
        finally:
            engine.dispose()
        assert version == "002"
