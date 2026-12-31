"""Real-mode adapter for the workspace supervisor. Only scoped ledger tools are available."""

import asyncio
import re
from datetime import UTC, datetime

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
    text = message.lower()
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
    if tools == {"sales", "inventory"}:
        return "balances"
    return tools.pop() if len(tools) == 1 else "clarify"


class RealSupervisor:
    def __init__(self, ledger, weather):
        self.ledger, self.weather = ledger, weather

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
            "weather": self.weather is not None,
        }

    async def run(self, q, ctx):
        tool = intent(q.message)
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
                return result(
                    "clarification",
                    "Choose a store and optional SKU in the selectors. Ask about current stock, recorded sales units or weather separately. Other calculations and periods are unavailable.",
                )
            if tool != "weather":
                row = db.execute(
                    """SELECT COUNT(*) n,COUNT(*)-COUNT(quantity) missing,
                       SUM(quantity) known,SUM(sold) sold,SUM(returned) returned,MAX(updated) stamp
                       FROM positions WHERE store=? AND (? IS NULL OR sku=?)""",
                    (q.location_id, q.sku_id, q.sku_id),
                ).fetchone()
                if not row["n"]:
                    return result("unavailable", "No matching position is available.")
                label = f"{q.location_id} · {q.sku_id or 'all products'}"
                sales = f"Since import, {row['sold']} units sold and {row['returned']} returned."
                if tool == "sales":
                    return result(
                        "success",
                        f"{label}. {sales}",
                        row["stamp"],
                        sold=row["sold"],
                        returned=row["returned"],
                    )
                extra = {}
                if tool == "balances":
                    label += ". " + sales.removesuffix(".")
                    extra = {"sold": row["sold"], "returned": row["returned"]}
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
        if self.weather:
            try:
                data = await asyncio.wait_for(self.weather.fetch(), timeout=12)
            except (TimeoutError, ValueError, TypeError):
                data = {}
            if data.get("status") in {"fresh", "cached"}:
                hour = datetime.now(UTC).replace(minute=0, second=0, microsecond=0).isoformat()
                for forecast in data["rows"]:
                    if forecast["observed_at"] == hour and forecast["temperature_2m"] is not None:
                        config = self.weather.settings
                        text = f"Open-Meteo.com hourly forecast (CC BY 4.0) at {config.weather_lat}, {config.weather_lon} for {hour}. {forecast['temperature_2m']} °C."
                        rain = forecast["precipitation"]
                        text += (
                            f" Precipitation {rain} mm."
                            if rain is not None
                            else " Precipitation unavailable."
                        )
                        return result("success", text, data["fetched_at"].isoformat(), **forecast)
        return result("unavailable", "Current Open-Meteo forecast unavailable for the workspace.")
