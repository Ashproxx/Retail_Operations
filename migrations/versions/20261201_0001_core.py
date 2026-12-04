"""Initial SQLAlchemy core schema; legacy SQLite ledgers remain separate.

Frozen baseline for new databases only. Never stamp an existing assessment database.
"""

import sqlalchemy as sa
from alembic import op

revision = "20261201_0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "domain_records",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("agent", sa.String(length=80), nullable=False),
        sa.Column("store_id", sa.String(length=128), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_domain_records_agent"), "domain_records", ["agent"], unique=False)
    op.create_index(op.f("ix_domain_records_store_id"), "domain_records", ["store_id"], unique=False)
    op.create_table(
        "poc_imports",
        sa.Column("id", sa.String(length=80), nullable=False),
        sa.Column("domain", sa.String(length=20), nullable=False),
        sa.Column("report", sa.JSON(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_poc_imports_domain"), "poc_imports", ["domain"], unique=False)
    op.create_table(
        "request_receipts",
        sa.Column("request_id", sa.String(length=36), nullable=False),
        sa.Column("owner", sa.String(length=64), nullable=False),
        sa.Column("feedback", sa.JSON(), nullable=True),
        sa.PrimaryKeyConstraint("request_id"),
    )
    op.create_index(op.f("ix_request_receipts_owner"), "request_receipts", ["owner"], unique=False)
    op.create_table(
        "retail_observations",
        sa.Column("identity", sa.String(length=64), nullable=False),
        sa.Column("store_id", sa.String(length=128), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.PrimaryKeyConstraint("identity"),
    )
    op.create_index(
        op.f("ix_retail_observations_store_id"), "retail_observations", ["store_id"], unique=False
    )
    op.create_table(
        "retail_products",
        sa.Column("sku_id", sa.String(length=128), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.PrimaryKeyConstraint("sku_id"),
    )
    op.create_table(
        "sales_events",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("txn_id", sa.String(length=128), nullable=False),
        sa.Column("store_id", sa.String(length=128), nullable=False),
        sa.Column("occurred_at", sa.String(length=40), nullable=False),
        sa.Column("received_at", sa.String(length=40), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("synthetic", sa.Boolean(), nullable=False),
        sa.Column("source", sa.String(length=40), nullable=False),
        sa.Column("digest", sa.String(length=64), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("txn_id"),
    )
    op.create_index(op.f("ix_sales_events_occurred_at"), "sales_events", ["occurred_at"], unique=False)
    op.create_index(op.f("ix_sales_events_received_at"), "sales_events", ["received_at"], unique=False)
    op.create_index(op.f("ix_sales_events_store_id"), "sales_events", ["store_id"], unique=False)
    op.create_table(
        "session_state",
        sa.Column("key", sa.String(length=64), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("key"),
    )
    op.create_table(
        "signed_rag_manifest",
        sa.Column("chunk_id", sa.String(length=128), nullable=False),
        sa.Column("signature", sa.String(length=64), nullable=False),
        sa.PrimaryKeyConstraint("chunk_id"),
    )
    op.create_table(
        "stores",
        sa.Column("id", sa.String(length=128), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("name"),
    )
    op.create_table(
        "weather_hourly",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("source", sa.String(length=40), nullable=False),
        sa.Column("observed_at", sa.String(length=40), nullable=False),
        sa.Column("fetched_at", sa.String(length=40), nullable=False),
        sa.Column("synthetic", sa.Boolean(), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("source", "observed_at", "fetched_at"),
    )
    op.create_index(op.f("ix_weather_hourly_fetched_at"), "weather_hourly", ["fetched_at"], unique=False)
    op.create_index(op.f("ix_weather_hourly_observed_at"), "weather_hourly", ["observed_at"], unique=False)
    op.create_table(
        "competitor_sales",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("week", sa.String(length=10), nullable=False),
        sa.Column("store_id", sa.String(length=128), nullable=False),
        sa.Column("category", sa.String(length=128), nullable=False),
        sa.Column("competitor", sa.String(length=128), nullable=False),
        sa.Column("units", sa.Integer(), nullable=False),
        sa.Column("revenue_paise", sa.Integer(), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(
            ["store_id"],
            ["stores.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("week", "store_id", "category", "competitor"),
    )
    op.create_index(op.f("ix_competitor_sales_category"), "competitor_sales", ["category"], unique=False)
    op.create_index(op.f("ix_competitor_sales_competitor"), "competitor_sales", ["competitor"], unique=False)
    op.create_index(op.f("ix_competitor_sales_store_id"), "competitor_sales", ["store_id"], unique=False)
    op.create_index(op.f("ix_competitor_sales_week"), "competitor_sales", ["week"], unique=False)
    op.create_table(
        "employees",
        sa.Column("employee_id", sa.String(length=128), nullable=False),
        sa.Column("store_id", sa.String(length=128), nullable=False),
        sa.Column("search_name", sa.String(length=256), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(
            ["store_id"],
            ["stores.id"],
        ),
        sa.PrimaryKeyConstraint("employee_id"),
    )
    op.create_index(op.f("ix_employees_search_name"), "employees", ["search_name"], unique=False)
    op.create_index(op.f("ix_employees_store_id"), "employees", ["store_id"], unique=False)
    op.create_table(
        "poc_stores",
        sa.Column("store_id", sa.String(length=128), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(
            ["store_id"],
            ["stores.id"],
        ),
        sa.PrimaryKeyConstraint("store_id"),
    )
    op.create_table(
        "sales_transactions",
        sa.Column("txn_id", sa.String(length=128), nullable=False),
        sa.Column("order_id", sa.String(length=128), nullable=False),
        sa.Column("store_id", sa.String(length=128), nullable=False),
        sa.Column("sku_id", sa.String(length=128), nullable=False),
        sa.Column("day", sa.String(length=10), nullable=False),
        sa.Column("category", sa.String(length=128), nullable=False),
        sa.Column("channel", sa.String(length=128), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("net_paise", sa.Integer(), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(
            ["sku_id"],
            ["retail_products.sku_id"],
        ),
        sa.ForeignKeyConstraint(
            ["store_id"],
            ["stores.id"],
        ),
        sa.PrimaryKeyConstraint("txn_id"),
    )
    op.create_index(op.f("ix_sales_transactions_category"), "sales_transactions", ["category"], unique=False)
    op.create_index(op.f("ix_sales_transactions_channel"), "sales_transactions", ["channel"], unique=False)
    op.create_index(op.f("ix_sales_transactions_day"), "sales_transactions", ["day"], unique=False)
    op.create_index(op.f("ix_sales_transactions_order_id"), "sales_transactions", ["order_id"], unique=False)
    op.create_index(op.f("ix_sales_transactions_sku_id"), "sales_transactions", ["sku_id"], unique=False)
    op.create_index(op.f("ix_sales_transactions_store_id"), "sales_transactions", ["store_id"], unique=False)
    op.create_table(
        "store_staffing",
        sa.Column("store_id", sa.String(length=128), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(
            ["store_id"],
            ["stores.id"],
        ),
        sa.PrimaryKeyConstraint("store_id"),
    )


def downgrade() -> None:
    raise RuntimeError("Destructive baseline downgrade is disabled; restore a verified backup.")
