"""Opt-in paired report corruption study using the real authenticated chat endpoint."""

import json
from collections import Counter
from unittest.mock import patch

from app.specialists.merge import merge
from app.specialists.supervisor_contracts import Claim
from tests.platform.phase6_lab import lab


def cases():
    policies = (
        "High priority support target",
        "How long do we keep tickets?",
        "How do we escalate overdue tickets?",
        "Stock mismatch SOP",
    )
    for i in range(8):
        item = dict(client_id="client-1", sku_id=f"sku-{1 + i * 3:03}", location_id=f"location-{2 + i % 2}")
        project = dict(client_id=f"client-{1 + i % 3}", project_id=f"project-{1 + i}")
        ticket = 1 + i if i < 4 else 31 + 3 * (i - 4)
        yield "sales", dict(item, message="Compare historical sales"), "inventory.quantity_change_7d"
        yield "reorder", dict(item, message="Show reorder needs"), "inventory.reorder_gap_units"
        yield "leave", dict(project, message="Staff leave"), "employees.approved_leave_workdays_next_7"
        yield "timeline", dict(project, message="Project deadlines"), "projects.overdue_milestones"
        yield (
            "ticket",
            dict(client_id="client-1", message=f"Show ticket-{ticket:03}"),
            "clients.ticket_status",
        )
        yield (
            "date",
            dict(client_id="client-1", message=f"Show ticket-{ticket:03} history"),
            "clients.ticket_event.0",
        )
        yield "policy", dict(client_id="client-1", message=policies[i % 4]), "clients.quotation."
        yield "draft", dict(project, message="Weekly report"), "clients.weekly_report"
        yield "unknown", dict(item, message="Inventory"), "inventory.what_if_14_days"
        yield "duplicate", dict(project, message="Project status"), "projects.rag"
        yield "source", dict(item, message="Stock level"), "inventory.on_hand"


def corrupt(kind, field, claims, sources, results, index):
    if kind == "draft":
        draft = next(r for r in results["clients"].rows if r.kind == "draft")
        draft.fields["body"] += f" Delivery guaranteed on 2030-01-{index + 1:02}."
        return
    claim = next(c for c in claims if c.id.startswith(field))
    if kind == "source" or (kind == "policy" and index >= 4):
        # Use a valid but unrelated key, so a citation-existence check would pass.
        claim.sources = [next(k for k in sources if k not in claim.sources)]
    elif kind == "duplicate":
        claims.append(claim.model_copy(deep=True))
    elif kind == "unknown":
        claims.append(
            Claim(
                id="inventory.invented",
                kind="metric",
                value=15,
                unit="%",
                text="Sales increased by 15%.",
                sources=claim.sources,
            )
        )
    elif kind == "date":
        claim.text = claim.text.replace("2026-", "2030-")
    elif kind == "policy":
        claim.text += " All refunds are guaranteed."
    elif kind == "ticket":
        wrong = "resolved" if claim.value == "open" else "open"
        claim.text = claim.text.replace(str(claim.value), wrong)
        claim.value = wrong
    else:
        claim.value = (claim.value or 0) + 1
        claim.text = f"{field.split('.')[-1]}: {claim.value} ({claim.unit})."


def evaluate():
    clean, rejected, totals = Counter(), Counter(), Counter()
    with lab() as (ask, _):
        for i, (kind, body, field) in enumerate(cases()):
            totals[kind] += 1
            body["session_id"] = f"clean-{i}"
            baseline = ask(body)
            if baseline.status in {"success", "insufficient_data"} and any(
                c.id.startswith(field) for c in baseline.claims
            ):
                clean[kind] += 1
            else:
                raise RuntimeError(f"Missing baseline {i} {kind} {baseline.status} {field}")

            def inject(results, selection, category=kind, key=field, index=i // 11):
                claims, sources = merge(results, selection)
                corrupt(category, key, claims, sources, results, index)
                return claims, sources

            # The mutation is test-only, after scoped reads and before response validation.
            with patch("app.specialists.supervisor.merge", inject):
                trial = ask(dict(body, session_id=f"fault-{i}"))
            if (
                trial.status == "unavailable"
                and not trial.results
                and not trial.claims
                and not trial.sources
                and "failed evidence verification" in trial.answer
                and all(step.status == "invalid" for step in trial.steps)
            ):
                rejected[kind] += 1
    return {
        "scope": "Synthetic paired fault injection, not the original research sample or an independent benchmark",
        "route": "/api/supervisor/chat",
        "pairs": totals.total(),
        "clean_accepted": clean.total(),
        "corrupt_rejected": rejected.total(),
        "missed": totals.total() - rejected.total(),
        "detection_rate": rejected.total() / totals.total(),
        "false_rejection_rate": 1 - clean.total() / totals.total(),
        "by_family": {
            key: {"pairs": n, "clean_accepted": clean[key], "corrupt_rejected": rejected[key]}
            for key, n in sorted(totals.items())
        },
    }


if __name__ == "__main__":
    report = evaluate()
    print(json.dumps(report, indent=2))
    if report["pairs"] != 88 or report["missed"] or report["false_rejection_rate"]:
        raise SystemExit(1)
