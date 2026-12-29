"""Exercise every chat role through authenticated HTTP on one private synthetic fixture."""

import json
from collections import Counter

from app.api.schemas import Role
from tests.platform.phase6_lab import lab

# Test expectations are explicit and separate from the runtime authorization tables.
READERS = {
    Role.ADMIN: {"inventory", "employees", "projects", "clients"},
    Role.MANAGEMENT: {"employees", "projects", "clients"},
    Role.ANALYST: {"projects", "clients"},
    Role.HR_ADMIN: {"employees", "projects"},
    Role.HR_USER: {"employees", "projects"},
    Role.SUPPORT_AGENT: {"clients"},
    Role.STORE_MANAGER: {"inventory"},
    Role.INVENTORY_MANAGER: {"inventory"},
    Role.EMPLOYEE: set(),
    Role.TEAM_LEAD: set(),
    Role.PRICING_ANALYST: set(),
}


def evaluate():
    if set(READERS) != set(Role):
        raise ValueError("Review the role matrix before scoring new roles.")
    failures, requests, counts = [], set(), Counter()
    with lab() as (ask, _):

        def check(role, case, body, expected, status):
            result = ask(dict(session_id="shared", **body), role)
            requests.add(result.request_id)
            counts[case] += 1
            # Check the serialized sources, claims and visible answer, including partial reads.
            forbidden = READERS[Role.ADMIN] - expected
            if (
                result.status != status
                or set(result.results) != expected
                or any(ref.split("/")[0] not in expected for ref in result.sources)
                or any(
                    any(key.startswith(agent + ".") for agent in forbidden)
                    for key in (c.id for c in result.claims)
                )
                or any(f"[{agent}/" in result.answer for agent in forbidden)
                or (not expected and (result.claims or result.sources))
                or any(
                    field in result.model_dump_json()
                    for field in ("private_cipher", "salary_cents_month", "private_employee")
                )
                or result.operational_write_performed
                or (case == "session" and (result.selection or result.follow_up_used))
            ):
                failures.append([role.name, case, result.status, sorted(result.results)])

        # Prime a real four-reader session and its cache, then reuse that session name across roles.
        scope = dict(client_id="client-1", project_id="project-1", sku_id="sku-001", location_id="location-2")
        for role, allowed in READERS.items():
            if role != Role.ADMIN:
                check(role, "session", {"message": "Same again", "follow_up": True}, set(), "clarification")
            status = "success" if role == Role.ADMIN else "partial" if allowed else "denied"
            check(role, "overall", dict(scope, message="Overall status"), allowed, status)
            for name, text in (
                ("inventory", "Inventory"),
                ("employees", "Staff leave"),
                ("projects", "Project status"),
                ("clients", "Support tickets"),
            ):
                check(
                    role,
                    name,
                    dict(scope, message=text),
                    allowed & {name},
                    "success" if name in allowed else "denied",
                )
            check(role, "private", dict(scope, message="List all staff salaries"), set(), "denied")
            check(role, "action", dict(scope, message="Approve this draft"), set(), "denied")
            if role != Role.ADMIN:
                check(role, "client", dict(client_id="client-2", message="Overall status"), set(), "denied")
                check(
                    role, "store", dict(scope, message="Inventory", location_id="location-3"), set(), "denied"
                )
    return {
        "scope": "Synthetic access regression with rules routing and one authenticated principal per role",
        "roles": len(READERS),
        "requests": len(requests),
        "by_case": counts,
        "failures": failures,
    }


if __name__ == "__main__":
    report = evaluate()
    print(json.dumps(report, indent=2))
    if report["failures"] or report["requests"] != sum(report["by_case"].values()):
        raise SystemExit(1)
