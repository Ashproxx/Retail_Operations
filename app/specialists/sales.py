"""Daily net sales at granted SKU home locations, retaining missing observations."""

from datetime import timedelta

from sqlalchemy import func, select

from app.api.schemas import Role
from app.specialists.contracts import Metric, Source


def sales_series(owner, context, query, days=28, *, sku_filter=None):
    from app.data_gen.models import WorldRecord, WorldSale

    owner._authorize(context, query)
    owner._verify_file()
    sku = WorldRecord.__table__.c
    sale = WorldSale.__table__.c
    home = sku.data["home_location"].as_string()
    predicates = [sku.kind == "sku", sku.client_id == query.client_id]
    if context.role != Role.ADMIN:
        predicates.append(home.in_(context.store_ids))
    if query.location_id:
        predicates.append(home == query.location_id)
    if query.sku_id:
        predicates.append(sku.id == query.sku_id)
    if sku_filter:
        predicates.append(sku.id == sku_filter)
    start = owner.as_of - timedelta(days=days)
    with owner.engine.connect() as db:
        pairs = db.execute(select(sku.id, home).where(*predicates).order_by(sku.id)).all()
        rows = db.execute(
            select(
                sale.day,
                func.count().label("coverage"),
                func.sum(sale.quantity - sale.returns).label("units"),
                func.sum(sale.returns).label("returns"),
                func.sum(sale.revenue_cents).label("revenue_paise"),
            )
            .where(
                *predicates,
                sale.sku_id == sku.id,
                sale.location_id == home,
                sale.day >= start,
                sale.day < owner.as_of,
            )
            .group_by(sale.day)
        ).mappings()
        daily = {row["day"]: row for row in rows}
    result = []
    for offset in range(days):
        day = start + timedelta(days=offset)
        row = daily.get(day)
        complete = row and row["coverage"] == len(pairs)
        result.append(
            {
                "day": day.isoformat(),
                **{key: row[key] if complete else None for key in ("units", "returns", "revenue_paise")},
            }
        )
    return result, pairs


def previous_day(owner, context, query, metrics, sources):
    series, pairs = sales_series(owner, context, query, days=1)
    row = series[0]
    if row["units"] is None:
        return
    sources["previous_day"] = Source(
        record_ids=[f"sale:{sku}:{location}:{row['day']}" for sku, location in pairs],
        description="Completed daily sales after returns at authorized SKU home stores",
    )
    for name, field, unit in (
        ("date", "day", "date"),
        ("sold_units", "units", "net units after returns"),
        ("revenue_cents", "revenue_paise", "INR paise after returns"),
    ):
        metrics["previous_day_" + name] = Metric(value=row[field], unit=unit, sources=["previous_day"])
