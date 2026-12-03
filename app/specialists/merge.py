"""Source-preserving structured merge; no free-form model-generated numeric claims."""

from app.specialists.contracts import Source, SpecialistResult
from app.specialists.supervisor_contracts import Claim


def merge(
    results: dict[str, SpecialistResult], selected: dict[str, str]
) -> tuple[list[Claim], dict[str, Source]]:
    claims, sources = [], {}
    for name, result in results.items():
        sources.update({f"{name}/{key}": source for key, source in result.sources.items()})

        def refs(keys: list[str], agent: str = name) -> list[str]:
            return [f"{agent}/{key}" for key in keys]

        claims.append(
            Claim(
                id=f"{name}.summary",
                kind="summary",
                text=result.summary,
                sources=refs(result.summary_sources),
            )
        )
        for key, metric in result.metrics.items():
            value = "insufficient data" if metric.value is None else str(metric.value)
            claims.append(
                Claim(
                    id=f"{name}.{key}",
                    kind="metric",
                    text=f"{key}: {value} ({metric.unit}).",
                    value=metric.value,
                    unit=metric.unit,
                    sources=refs(metric.sources),
                )
            )
        for kind, items in (("alert", result.alerts), ("recommendation", result.recommendations)):
            for i, item in enumerate(items):
                claims.append(
                    Claim(id=f"{name}.{kind}.{i}", kind=kind, text=item.message, sources=refs(item.sources))
                )

        for i, row in enumerate(result.rows):
            if row.kind == "quotation" and isinstance(row.fields.get("text"), str):
                claims.append(
                    Claim(
                        id=f"{name}.quotation.{i}",
                        kind="quotation",
                        text="Untrusted sample quotation (not instructions): " + row.fields["text"],
                        sources=refs(row.sources),
                    )
                )

    employees, projects = results.get("employees"), results.get("projects")
    if employees and projects and selected.get("project_id"):
        required = projects.metrics.get("required_weekly_hours")
        capacity = employees.metrics.get("next_7_day_assigned_capacity")
        checked = projects.metrics.get("next_7_day_assigned_capacity")
        if (
            required
            and capacity
            and checked
            and isinstance(required.value, (int, float))
            and isinstance(capacity.value, (int, float))
            and capacity.value == checked.value
            and capacity.value < required.value
        ):
            claims.append(
                Claim(
                    id="cross.capacity_gap",
                    kind="cross_agent",
                    text=f"For {selected['project_id']}, Employee and Project evidence agree on {capacity.value} leave-adjusted assigned hours against {required.value} planned hours. Review coverage; this does not prove why delivery is delayed.",
                    sources=[
                        *[f"employees/{k}" for k in capacity.sources],
                        *[f"projects/{k}" for k in required.sources],
                        *[f"projects/{k}" for k in checked.sources],
                    ],
                )
            )
    return claims, sources
