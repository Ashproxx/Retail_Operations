"""Alembic environment shared by the sanitized CLI and migration checks."""

import os

from alembic import context
from sqlalchemy import create_engine
from sqlalchemy.engine import Connection
from sqlalchemy.pool import NullPool

from app.db.migrate import validated_url
from app.db.schema import metadata

config = context.config
target_metadata = metadata()


def run(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


if context.is_offline_mode():
    context.configure(
        url=validated_url(config.attributes.get("url") or os.environ["RETAILOPS_DATABASE_URL"]),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()
elif config.attributes.get("connection") is not None:
    run(config.attributes["connection"])
else:
    engine = create_engine(
        validated_url(os.environ["RETAILOPS_DATABASE_URL"]),
        poolclass=NullPool,
        hide_parameters=True,
    )
    try:
        with engine.connect() as connection:
            run(connection)
    finally:
        engine.dispose()
