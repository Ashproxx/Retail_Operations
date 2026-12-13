"""Exact names from authorized snapshot records; no fuzzy identity guesses or private fields."""

import re
import unicodedata
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from sqlalchemy import select

from app.api.schemas import RequestContext, Role
from app.security.policy import PERMISSIONS, AccessDenied
from app.specialists.contracts import InventoryQuery

if TYPE_CHECKING:
    from app.specialists.registry import Registry


@dataclass
class Resolution:
    selected: dict[str, str]
    text: str
    named: set[str] = field(default_factory=set)
    problem: str | None = None


def normalize(value: str) -> str:
    return " ".join(re.findall(r"\w+", unicodedata.normalize("NFKC", value).casefold()))


def authorized_clients(registry: "Registry", context: RequestContext) -> dict[str, list[str]]:
    """The same server-owned scope for name resolution and UI discovery."""
    from app.specialists.operations import PROJECT_ROLES, WORKFORCE_ROLES

    owner = registry._owners["projects"]
    owner._verify_file()
    candidates = (
        {"client-1", "client-2", "client-3"}
        if context.role == Role.ADMIN
        else set().union(*(o.grants.get(context.principal_id, ()) for o in registry._owners.values()))
    )
    allowed: dict[str, list[str]] = {}
    for client in candidates:
        for name, reader in registry._owners.items():
            try:
                if name == "inventory":
                    reader._authorize(context, InventoryQuery(client_id=client, mode="portfolio"))
                elif name == "clients":
                    reader.authorize(context, client)
                else:
                    reader._scope(context, client, PROJECT_ROLES if name == "projects" else WORKFORCE_ROLES)
                allowed.setdefault(client, []).append(name)
            except AccessDenied:
                pass
    return allowed


def resolve(
    registry: "Registry",
    context: RequestContext,
    message: str,
    chosen: dict[str, str],
    *,
    default_client: str | None = None,
) -> Resolution:
    from app.data_gen.models import WorldRecord
    from app.specialists.operations import PROJECT_ROLES

    owner = registry._owners["projects"]
    allowed = authorized_clients(registry, context)
    table = WorldRecord.__table__
    result = Resolution(chosen.copy(), " " + normalize(message) + " ")
    selected = result.selected
    with owner.engine.connect() as db:

        def match(kind: str, statement, field: str) -> str | None:
            rows = db.execute(statement).mappings()
            matches = set()
            aliases = set()
            for row in rows:
                name = row["name"]
                if not isinstance(name, str):
                    continue
                alias = normalize(name.removesuffix(" (fictional)"))
                if alias and " " + alias + " " in result.text:
                    matches.add(row["id"])
                    aliases.add(alias)
            if matches:
                if len(matches) != 1 or (field in selected and selected[field] not in matches):
                    return f"Select one explicit {kind} ID; the name is ambiguous or conflicts with your selection."
                selected[field] = matches.pop()
                result.named.add(field)
                for alias in aliases:
                    result.text = result.text.replace(" " + alias + " ", " ")
            return None

        columns = select(table.c.id, table.c.data["name"].as_string().label("name"))
        problem = match(
            "client", columns.where(table.c.kind == "client", table.c.id.in_(allowed)), "client_id"
        )
        if problem:
            result.problem = problem
            return result
        client = selected.get("client_id", default_client)
        if re.search(r"\bstyle \d+\b", result.text):
            # The same style is shared by several sizes and clients. Only match a complete catalog label.
            if "inventory" in allowed.get(client, []):
                label = (
                    table.c.data["name"].as_string()
                    + " "
                    + table.c.data["size"].as_string()
                    + " "
                    + table.c.data["color"].as_string()
                )
                result.problem = match(
                    "SKU",
                    select(table.c.id, label.label("name")).where(
                        table.c.kind == "sku", table.c.client_id == client
                    ),
                    "sku_id",
                )
            if result.problem or re.search(r"\bstyle \d+\b", result.text):
                result.problem = (
                    "Select one authorized client and supply the full style, size and color, or use a SKU ID."
                )
                return result
        if client in allowed:
            try:
                owner._scope(context, client, PROJECT_ROLES)
                problem = match(
                    "project",
                    columns.where(table.c.kind == "project", table.c.client_id == client),
                    "project_id",
                )
                if problem:
                    result.problem = problem
                    return result
            except AccessDenied:
                pass
        if context.role == Role.ADMIN or {
            "inventory.read",
            "forecast.read",
            "supply.read",
        } <= PERMISSIONS.get(context.role, set()):
            locations = columns.where(table.c.kind == "location")
            if context.role != Role.ADMIN:
                locations = locations.where(table.c.id.in_(context.store_ids))
            problem = match("location", locations, "location_id")
            if problem:
                result.problem = problem
    return result
