"""Real-mode adapter for the workspace supervisor. Only scoped ledger tools are available."""

import asyncio
import re
from datetime import UTC, datetime, time, timedelta

from pydantic import Field

from app.api.schemas import Contract, Role
from app.real.ledger import Identifier
from app.security.policy import PERMISSIONS, AccessDenied


class Question(Contract):
    message: str = Field(min_length=1, max_length=4000)
    session_id: str = Field(min_length=1, max_length=128)
    client_id: Identifier
    location_id: Identifier | None = None
    sku_id: Identifier | None = None


def intent(message):
    text = message.casefold().replace("’", "'")
    text = re.sub(r"\b(?:my|our|this|the selected) client[' ]s\b", "selected", text)
    text = re.sub(r"\b(?:can|could|may) (?:i|we) (?:see|check|view|have)\b|\bright now\b", " ", text)
    text = re.sub(r"\bnet units\b", "units sold", text)
    if re.search(
        r"\b(hr|projects?|tasks?|employees?|staff|attendance|workforce|tickets?|clients?|customers?|leave|salary|payroll)\b",
        text,
    ):
        return "unavailable"
    # Unknown modifiers may specify another product, store, metric or reporting period.
    allowed = set(
        "show tell me please what s is are do we have did sell how many much units unit items "
        "current currently now the my our in on hand this at selected store location product sku "
        "for here stock inventory left remaining available count total quantity level levels "
        "recorded sales sold sale returns returned gross since import and weather temperature "
        "yesterday today were was has been have "
        "rain precipitation forecast like".split()
    )
    if re.search(r"[^a-z\s?.,!']", text) or set(re.findall(r"[a-z]+", text)) - allowed:
        return "clarify"
    tools = set()
    if re.search(r"\b(stock|inventory|available|on hand|left|remaining)\b", text):
        tools.add("inventory")
    if re.search(r"\b(sales?|sold|sell|returns?|returned)\b", text):
        tools.add("sales")
    if re.search(r"\b(weather|temperature|rain|precipitation)\b", text):
        tools.add("weather")
    if "forecast" in text and tools != {"weather"}:
        return "clarify"
    if re.search(r"\b(today|yesterday)\b", text):
        if tools != {"sales"} or "since" in text or len(set(re.findall(r"\b(today|yesterday)\b", text))) > 1:
            return "clarify"
    if tools == {"sales", "inventory"}:
        return "balances"
    return tools.pop() if len(tools) == 1 else "clarify"


def scoped_message(q):
    """Remove only identifiers that agree with the authenticated selectors."""
    text = q.message.casefold().rstrip(" .?!")
    for prefix, value in [(r"store|location", q.location_id), (r"sku|product", q.sku_id)]:
        if value:
            text = re.sub(rf"\b(?:{prefix})\s+{re.escape(value.casefold())}(?![\w.-])", "selected", text)
    return text


def sales_report(db, q, zone, row, message):
    """Days are local calendar days. Receipt time orders updates, occurrence time assigns sales."""
    opened = db.execute("SELECT opened FROM real_ledger").fetchone()[0]
    sku = " AND m.sku=?" if q.sku_id else ""
    keys = (q.location_id, q.sku_id) if q.sku_id else (q.location_id,)
    watermark = (
        db.execute(
            "SELECT MAX(m.stamp) FROM movements m WHERE m.store=? AND m.kind IN ('sale','return','exception_return','quarantined_return')"
            + sku,
            keys,
        ).fetchone()[0]
        or opened
    )
    period = re.search(r"\b(today|yesterday)\b", message)
    if not period:
        return "success", "Since import", row["sold"], row["returned"], watermark
    today = datetime.now(zone).date()
    day = today - timedelta(days=int(period[1] == "yesterday"))
    start = datetime.combine(day, time.min, zone)
    end = start + timedelta(days=1)
    label = f"{day} ({zone.key})"
    baseline = datetime.fromisoformat(opened)
    if end <= baseline:
        return "unavailable", f"{label} precedes the opening snapshot at {opened}.", None, None, watermark
    status = "success"
    if start < baseline:
        status = "partial"
        label += f", partial records since import at {opened}"
    bounds = start.astimezone(UTC).isoformat(), end.astimezone(UTC).isoformat()
    sold = db.execute(
        """SELECT COALESCE(SUM(e.quantity),0) FROM sales_events e
           JOIN movements m ON m.txn=e.txn_id AND m.store=e.store_id
           WHERE e.store_id=? AND e.occurred_at>=? AND e.occurred_at<? AND m.kind='sale'"""
        + sku,
        (q.location_id, *bounds, *keys[1:]),
    ).fetchone()[0]
    returned = db.execute(
        """SELECT COALESCE(SUM(m.units),0) FROM movements m
           WHERE m.store=? AND m.stamp>=? AND m.stamp<? AND m.kind IN ('return','exception_return','quarantined_return')"""
        + sku,
        (q.location_id, *bounds, *keys[1:]),
    ).fetchone()[0]
    return status, label, sold, returned, watermark


class RealSupervisor:
    def __init__(self, ledger, weather, mapped=None):
        self.ledger, self.weather = ledger, weather
        self.mapped = mapped or {}

    def options(self, ctx):
        permissions = PERMISSIONS.get(ctx.role, ())
        if not {"inventory.read", "analytics.read"}.intersection(permissions):
            raise AccessDenied("No real ledger access.")
        with self.ledger.connect() as db:
            stores = [
                dict(r)
                for r in db.execute("SELECT id,name,client AS client_id FROM stores ORDER BY id")
                if self.ledger.allowed(ctx, r["client_id"], r["id"])
            ]
            clients = sorted({s["client_id"] for s in stores})
            skus = [
                dict(r)
                for r in db.execute("SELECT id,name,client AS client_id FROM products ORDER BY id")
                if r["client_id"] in clients
            ]
        return {
            "source": "REAL",
            "role": ctx.role,
            "locations": stores,
            "skus": skus,
            "clients": [{"id": c, "name": c} for c in clients],
            "write": ctx.role in (Role.ADMIN, Role.STORE_MANAGER),
            "inventory": "inventory.read" in permissions,
            "sales": "analytics.read" in permissions,
            "weather": self.weather is not None or any(s["id"] in self.mapped for s in stores),
        }

    async def run(self, q, ctx):
        message = scoped_message(q)
        tool = intent(message)
        scope = {"client_id": q.client_id, "location_id": q.location_id, "sku_id": q.sku_id}

        def result(status, message, stamp=None, **values):
            suffix = f"Data as of {stamp}." if stamp else "Data as of time unavailable."
            return {
                "source": "REAL",
                "status": status,
                "scope": scope,
                "as_of": stamp,
                "answer": f"{message} {suffix}",
                "measurements": values,
            }

        if not q.location_id:
            if q.client_id not in {c["id"] for c in self.options(ctx)["clients"]}:
                raise AccessDenied("No client access.")
            return result("clarification", "Select one authorized store before asking.")
        permissions = PERMISSIONS.get(ctx.role, ())
        action = (
            "analytics.read"
            if tool == "sales" or (tool != "inventory" and "inventory.read" not in permissions)
            else "inventory.read"
        )
        with self.ledger.connect() as db:
            self.ledger.scope(db, ctx, q.client_id, q.location_id, action)
            if tool == "balances":
                self.ledger.scope(db, ctx, q.client_id, q.location_id, "inventory.read")
                self.ledger.scope(db, ctx, q.client_id, q.location_id, "analytics.read")
            if tool == "unavailable":
                return result("unavailable", "Real HR, project and client records are unavailable.")
            if tool == "clarify":
                if re.search(r"\b(?:net sales|revenue|quarter)\b", message):
                    return result(
                        "clarification",
                        "Sales amounts and quarterly totals are unavailable. Ask for recorded units sold or returned today, yesterday or since import.",
                    )
                return result(
                    "clarification",
                    "Choose a store and optional SKU in the selectors. Ask about current stock, recorded sales units today, yesterday or since import, or weather separately.",
                )
            if tool != "weather":
                row = self.ledger.balance(db, q.location_id, q.sku_id)
                if not row["n"]:
                    return result("unavailable", "No matching position is available.")
                label = f"{q.location_id} · {q.sku_id or 'all products'}"
                if tool != "sales" and row["oldest"] != row["stamp"]:
                    label += f". Oldest position update {row['oldest']}"
                extra = {}
                if tool in {"sales", "balances"}:
                    status, period, sold, returned, watermark = sales_report(
                        db, q, self.ledger.zone(q.location_id), row, message
                    )
                    if status == "unavailable":
                        return result(status, f"{label}. {period}", watermark)
                    sales = f"{period}, {sold} units sold and {returned} returned. Net units {sold - returned}. Only recorded events are counted."
                    extra = {"sold": sold, "returned": returned}
                    if re.search(r"\bnet units\b", message):
                        extra["net_units"] = sold - returned
                if tool == "sales":
                    return result(status, f"{label}. {sales}", watermark, **extra)
                if tool == "balances":
                    label += f". {sales} Sales data as of {watermark}"
                if row["missing"]:
                    known = f" Known subtotal of {row['known']} units." if row["known"] is not None else ""
                    return result(
                        "partial",
                        f"{label}. Total stock unknown for {row['missing']} of {row['n']} positions.{known}",
                        row["stamp"],
                        stock=None,
                        known_subtotal=row["known"],
                        unknown=row["missing"],
                        **extra,
                    )
                return result(
                    "success",
                    f"{label}. {row['known']} units in stock.",
                    row["stamp"],
                    stock=row["known"],
                    unknown=0,
                    **extra,
                )
        weather = self.mapped.get(q.location_id, self.weather)
        if weather:
            try:
                data = await asyncio.wait_for(weather.fetch(), timeout=12)
            except (TimeoutError, ValueError, TypeError):
                data = {}
            if data.get("status") in {"fresh", "cached"}:
                hour = datetime.now(UTC).replace(minute=0, second=0, microsecond=0).isoformat()
                for forecast in data["rows"]:
                    if forecast["observed_at"] == hour and forecast["temperature_2m"] is not None:
                        config = weather.settings
                        location = (
                            f"Store {q.location_id}"
                            if q.location_id in self.mapped
                            else "Workspace coordinates, no store mapping verified"
                        )
                        age = max(0, int((datetime.now(UTC) - data["fetched_at"]).total_seconds()))
                        text = f"{location}. Open-Meteo.com hourly forecast (CC BY 4.0) at {config.weather_lat}, {config.weather_lon} for {hour}. Retrieved {age} seconds ago. {forecast['temperature_2m']} °C."
                        rain = forecast["precipitation"]
                        text += (
                            f" Precipitation {rain} mm."
                            if rain is not None
                            else " Precipitation unavailable."
                        )
                        return result("success", text, data["fetched_at"].isoformat(), **forecast)
        return result("unavailable", "Current Open-Meteo forecast unavailable for the workspace.")
