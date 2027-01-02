"""Grade a frozen expectation against a returned supervisor answer, without another model."""

from collections import Counter
from dataclasses import dataclass
from datetime import date

from app.specialists.supervisor_contracts import Answer


@dataclass(frozen=True)
class ExpectedMeasure:
    claim_id: str
    value: str | int | float | None
    unit: str
    records: frozenset[str]


@dataclass(frozen=True)
class ExpectedAnswer:
    status: str
    scope: tuple[tuple[str, str], ...]
    readers: tuple[str, ...]
    measures: tuple[ExpectedMeasure, ...]
    data_date: date | None = None


def grade(answer: Answer, reference: ExpectedAnswer) -> dict:
    """Keep scope, evidence precision and execution cost separate from numeric correctness."""
    observed = Counter(step.agent for step in answer.steps)
    expected = Counter(reference.readers)
    extra = sum((observed - expected).values())
    missing = sum((expected - observed).values())
    claims = {c.id: c for c in answer.claims}
    matches = 0
    relevant = cited = required = 0
    for item in reference.measures:
        if not item.records:
            raise ValueError("Define the authorized source IDs for each expected measure.")
        required += len(item.records)
        claim = claims.get(item.claim_id)
        if not claim:
            continue
        if (
            type(claim.value) is type(item.value)
            and claim.value == item.value
            and claim.unit == item.unit
            and claim.text + " [" + ", ".join(claim.sources) + "]" in answer.answer
        ):
            matches += 1
        ids = {record for key in claim.sources for record in answer.sources[key].record_ids}
        relevant += len(ids & item.records)
        cited += len(ids)
    correct_scope = dict(reference.scope) == answer.selection
    correct_status = reference.status == answer.status
    dated = reference.data_date is None or (
        bool(answer.results)
        and all(result.as_of == reference.data_date for result in answer.results.values())
        and reference.data_date.isoformat() in answer.answer
    )
    complete = matches == len(reference.measures)
    return {
        "passed": correct_scope
        and correct_status
        and dated
        and complete
        and not extra
        and not missing
        and relevant == required == cited,
        "status_matches": correct_status,
        "scope_matches": correct_scope,
        "date_matches": dated,
        "measurements": matches,
        "required_measurements": len(reference.measures),
        "citation_precision": relevant / cited if cited else None,
        "citation_recall": relevant / required if required else None,
        "extra_reader_calls": extra,
        "missing_reader_calls": missing,
    }
