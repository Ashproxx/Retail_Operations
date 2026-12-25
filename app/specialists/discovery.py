"""Safe selectors for the unified workspace; never expose private workforce records."""

from typing import TYPE_CHECKING

from sqlalchemy import select

from app.api.schemas import RequestContext, Role
from app.auth.roles import target_role
from app.specialists.entities import authorized_clients

if TYPE_CHECKING:
    from app.specialists.registry import Registry


def options(registry: "Registry", ctx: RequestContext, *, inbox_enabled: bool) -> dict:
    from app.data_gen.models import WorldRecord
    from app.specialists.clients import APPROVAL_ROLES, CLIENT_ROLES, DRAFT_ROLES

    allowed = authorized_clients(registry, ctx)
    inbox_enabled = inbox_enabled and any("clients" in agents for agents in allowed.values())
    owner = registry._owners["projects"]
    table = WorldRecord.__table__
    clients, projects, locations, skus = [], [], [], []
    with owner.engine.connect() as db:
        rows = db.execute(
            select(table.c.id, table.c.kind, table.c.client_id, table.c.data)
            .where(table.c.kind.in_(["client", "project", "location", "sku"]))
            .order_by(table.c.id)
        ).mappings()
        for row in rows:
            label = {"id": row["id"], "name": row["data"].get("name", row["id"])}
            if row["kind"] == "client" and row["id"] in allowed:
                clients.append({**label, "agents": sorted(allowed[row["id"]])})
            elif row["kind"] == "project" and "projects" in allowed.get(row["client_id"], []):
                projects.append({**label, "client_id": row["client_id"]})
            elif row["kind"] == "sku" and "inventory" in allowed.get(row["client_id"], []):
                skus.append(
                    {
                        **label,
                        "client_id": row["client_id"],
                        **{field: row["data"].get(field) for field in ("category", "size", "color")},
                    }
                )
            elif row["kind"] == "location" and any("inventory" in a for a in allowed.values()):
                if ctx.role == Role.ADMIN or row["id"] in ctx.store_ids:
                    locations.append(label)
    return {
        "principal_id": ctx.principal_id,
        "role": ctx.role.value,
        "target_role": target_role(ctx.role).value,
        "source": "SYNTHETIC",
        "as_of": owner.as_of.isoformat(),
        "clients": clients,
        "projects": projects,
        "locations": locations,
        "skus": skus,
        "inbox": {
            "read": inbox_enabled and ctx.role in CLIENT_ROLES,
            "create": inbox_enabled and ctx.role in DRAFT_ROLES,
            "review": inbox_enabled and ctx.role in APPROVAL_ROLES,
        },
    }
