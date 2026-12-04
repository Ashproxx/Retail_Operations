"""Register the complete SQLAlchemy schema independent of import order."""

from importlib import import_module

from sqlalchemy import MetaData

from app.models.database import Base


def metadata() -> MetaData:
    for module in (
        "app.integration.repository",
        "app.conversation.catalog",
        "app.enterprise.data",
        "app.employees.data",
        "app.realtime.data",
        "app.auth.models",
        "app.data_gen.models",
    ):
        import_module(module)
    return Base.metadata
