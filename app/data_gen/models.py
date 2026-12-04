"""Portable synthetic records, explicit links and constrained daily stock arithmetic."""

from datetime import date

from sqlalchemy import JSON, Boolean, CheckConstraint, Date, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.database import Base


class WorldRun(Base):
    __tablename__ = "world_runs"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    config: Mapped[dict] = mapped_column(JSON)
    digest: Mapped[str] = mapped_column(String(64))


class WorldRecord(Base):
    __tablename__ = "world_records"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("world_runs.id"), index=True)
    kind: Mapped[str] = mapped_column(String(32), index=True)
    client_id: Mapped[str | None] = mapped_column(ForeignKey("world_records.id"), nullable=True)
    source: Mapped[str] = mapped_column(String(32))
    data: Mapped[dict] = mapped_column(JSON)
    __table_args__ = (CheckConstraint("source = 'SYNTHETIC'", name="world_synthetic_only"),)


class WorldLink(Base):
    __tablename__ = "world_links"
    from_id: Mapped[str] = mapped_column(ForeignKey("world_records.id"), primary_key=True)
    to_id: Mapped[str] = mapped_column(ForeignKey("world_records.id"), primary_key=True)
    relation: Mapped[str] = mapped_column(String(32), primary_key=True)


class WorldSale(Base):
    __tablename__ = "world_sales"
    sku_id: Mapped[str] = mapped_column(ForeignKey("world_records.id"), primary_key=True)
    location_id: Mapped[str] = mapped_column(ForeignKey("world_records.id"), primary_key=True)
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    demand: Mapped[int] = mapped_column(Integer)
    quantity: Mapped[int] = mapped_column(Integer)
    unmet: Mapped[int] = mapped_column(Integer)
    returns: Mapped[int] = mapped_column(Integer)
    opening: Mapped[int] = mapped_column(Integer)
    received: Mapped[int] = mapped_column(Integer)
    closing: Mapped[int] = mapped_column(Integer)
    unit_price_cents: Mapped[int] = mapped_column(Integer)
    revenue_cents: Mapped[int] = mapped_column(Integer)
    promotion: Mapped[bool] = mapped_column(Boolean)
    __table_args__ = (
        CheckConstraint(
            "demand >= 0 AND quantity >= 0 AND unmet >= 0 AND returns >= 0 AND returns <= quantity",
            name="world_sale_nonnegative",
        ),
        CheckConstraint(
            "opening >= 0 AND received >= 0 AND closing >= 0 AND unit_price_cents > 0",
            name="world_stock_nonnegative",
        ),
        CheckConstraint("quantity + unmet = demand", name="world_demand_balance"),
        CheckConstraint("opening + received + returns - quantity = closing", name="world_stock_balance"),
        CheckConstraint(
            "(quantity - returns) * unit_price_cents = revenue_cents", name="world_revenue_balance"
        ),
    )
