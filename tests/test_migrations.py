"""The Alembic revisions, run on a throwaway SQLite file under tmp_path.

The engine is built here from that file only: never from .env, DATABASE_URL or any real
database, and alembic.ini is not read."""

import importlib.util
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy.dialects import postgresql

from icp_chatbot.store.models import EnrichmentRun

VERSIONS = Path(__file__).parent.parent / "alembic" / "versions"
CONTEXT = EnrichmentRun.__table__.c.context


def revision(name: str):
    spec = importlib.util.spec_from_file_location(f"alembic_revision_{name}", VERSIONS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class SpyOp:
    """Passes every operation to Alembic, keeping the columns a revision adds."""

    def __init__(self, real):
        self._real, self.added = real, []

    def add_column(self, table_name, column, **kw):
        self.added.append(column)
        return self._real.add_column(table_name, column, **kw)

    def __getattr__(self, name):
        return getattr(self._real, name)


def run(engine: sa.Engine, step) -> None:
    with engine.begin() as conn, Operations.context(MigrationContext.configure(conn)):
        step()


def columns(engine: sa.Engine) -> dict[str, dict]:
    return {c["name"]: c for c in sa.inspect(engine).get_columns("enrichment_runs")}


@pytest.fixture
def db(tmp_path):
    engine = sa.create_engine(f"sqlite:///{tmp_path / 'migrations.db'}")
    yield engine
    engine.dispose()


def at_0001_before_the_context_column(engine: sa.Engine) -> None:
    """A database migrated to 0001 before the context column was added to the models."""
    run(engine, revision("0001_initial_schema").upgrade)
    with engine.begin() as conn:
        conn.execute(sa.text("ALTER TABLE enrichment_runs DROP COLUMN context"))
        conn.execute(
            sa.text(
                "INSERT INTO enrichment_runs (session_id, website, pages, outcome, seed, "
                "duration_ms, input_tokens, output_tokens, created_at) VALUES ('s1', "
                "'https://acme.test', '[]', 'ok', '{}', 0, 0, 0, :at)"
            ),
            {"at": "2026-10-01 00:00:00.000000"},  # SQLAlchemy's SQLite datetime format
        )
    assert "context" not in columns(engine)


def old_row_context(engine: sa.Engine):
    with engine.connect() as conn:
        return conn.execute(sa.select(CONTEXT)).scalar_one()  # read as the model reads it


def test_0002_adds_the_context_column_to_an_existing_database_and_reverts(db, monkeypatch):
    at_0001_before_the_context_column(db)
    rev = revision("0002_enrichment_context")
    spy = SpyOp(rev.op)
    monkeypatch.setattr(rev, "op", spy)

    run(db, rev.upgrade)
    column = columns(db)["context"]
    assert column["nullable"] is False and "{}" in str(column["default"])
    assert old_row_context(db) == {}  # rows written before the column read as empty
    # the same type as the model: JSONB on Postgres, plain JSON elsewhere
    [added] = spy.added
    pg = postgresql.dialect()
    assert added.type.compile(dialect=pg) == CONTEXT.type.compile(dialect=pg) == "JSONB"
    assert added.type.compile(dialect=db.dialect) == "JSON"

    run(db, rev.downgrade)
    assert "context" not in columns(db)
    run(db, rev.upgrade)
    assert "context" in columns(db) and old_row_context(db) == {}


def test_0002_leaves_a_fresh_database_alone(db):
    run(db, revision("0001_initial_schema").upgrade)  # built from today's models: has the column
    run(db, revision("0002_enrichment_context").upgrade)
    assert "context" in columns(db)
