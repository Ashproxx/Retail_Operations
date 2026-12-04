"""Migration operations never infer a database or adopt existing legacy tables."""

from io import StringIO
from pathlib import Path

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.exc import ArgumentError
from sqlalchemy.pool import NullPool

from app.db.schema import metadata

ROOT = Path(__file__).resolve().parents[2]


def configuration(output: StringIO | None = None) -> Config:
    config = Config(output_buffer=output)
    config.set_main_option("script_location", str(ROOT / "migrations"))
    return config


def validated_url(url: str) -> str:
    try:
        parsed = make_url(url)
    except ArgumentError:
        raise ValueError("Supply an explicit SQLAlchemy database URL.") from None
    if parsed.drivername not in {"sqlite+pysqlite", "postgresql+psycopg"}:
        raise ValueError("Use sqlite+pysqlite or postgresql+psycopg.")
    if not parsed.database or parsed.database == ":memory:":
        raise ValueError("Migrations require an explicit persistent database.")
    return url


def require_current(engine: Engine) -> None:
    """Fail closed on absent/unknown revisions and model/schema drift; no DDL."""
    expected = set(ScriptDirectory.from_config(configuration()).get_heads())
    with engine.connect() as connection:
        context = MigrationContext.configure(connection, opts={"compare_type": True})
        if set(context.get_current_heads()) != expected:
            raise RuntimeError("Database migration required; run python -m app.db upgrade.")
        if compare_metadata(context, metadata()):
            raise RuntimeError("Database schema differs from the migrated application schema.")


def upgrade(url: str) -> None:
    engine = create_engine(validated_url(url), poolclass=NullPool, hide_parameters=True)
    try:
        with engine.begin() as connection:
            tables = set(inspect(connection).get_table_names())
            if tables and "alembic_version" not in tables:
                raise ValueError("Existing unmanaged database: use a new isolated database.")
            config = configuration()
            config.attributes["connection"] = connection
            command.upgrade(config, "head")
        require_current(engine)
    finally:
        engine.dispose()


def check(url: str) -> None:
    engine = create_engine(validated_url(url), poolclass=NullPool, hide_parameters=True)
    try:
        require_current(engine)
    finally:
        engine.dispose()


def sql(url: str) -> str:
    output = StringIO()
    config = configuration(output)
    config.attributes["url"] = validated_url(url)
    command.upgrade(config, "head", sql=True)
    return output.getvalue()
