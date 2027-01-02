"""Independent synthetic ticket and leave observations, retained by published revision."""

import json
from collections import Counter
from datetime import date
from pathlib import Path

from app.data_gen.generate import Config, World, canonical
from app.data_gen.ledger import manifest, read_only

HISTORY = "operations-history.jsonl"
FIELDS = {
    "ticket": ("status", "created_on", "resolved_on"),
    "leave": ("employee_id", "start", "end", "status"),
}


def configuration(path: Path) -> Config:
    raw = manifest(path)
    return Config(
        date.fromisoformat(raw["as_of"]),
        raw["seed"],
        raw["months"],
        raw.get("operations_evidence", False),
        date.fromisoformat(raw["sales_anchor"]) if "sales_anchor" in raw else None,
        date.fromisoformat(raw["operations_anchor"]) if "operations_anchor" in raw else None,
        # Pre-migration snapshots regenerated these records on their publication day.
        # Preserve the latest verified generation, independently of older ticket dates.
        date.fromisoformat(raw.get("finalized_anchor", raw["as_of"])),
    )


def observation(path: Path, config: Config) -> dict:
    def facts(kind, data):
        return [data[field] for field in FIELDS[kind]]

    expected = {
        item["id"]: facts(item["kind"], item["data"])
        for item in World(config).records
        if item["kind"] in FIELDS
    }
    with read_only(path) as db:
        actual = {
            k: facts(kind, json.loads(data))
            for k, kind, data in db.execute(
                "SELECT id,kind,data FROM world_records WHERE kind IN ('ticket','leave')"
            )
        }
    if actual != expected:
        raise ValueError("Ticket status or leave dates disagree with the synthetic source.")
    return {"as_of": config.as_of.isoformat(), "records": actual}


def finalized(path: Path) -> dict:
    """Compare the identities and values of retained, finalized business observations."""
    fields = {"attendance": ("employee_id", "date"), "work_week": ("assignment_id", "start", "end")}
    observations = {}
    with read_only(path) as db:
        for identity, kind, raw in db.execute(
            "SELECT id,kind,data FROM world_records WHERE kind IN ('attendance','work_week','delivery')"
        ):
            data = json.loads(raw)
            key = (kind, *(data[name] for name in fields[kind])) if kind in fields else (kind, identity)
            if key in observations:
                raise ValueError("Duplicate finalized operations record.")
            observations[key] = (identity, data)
    return observations


def check_finalized(previous: Path, current: Path) -> None:
    old, new = finalized(previous), finalized(current)
    # The fixed synthetic panel always contains 30 attendance days and four
    # work weeks per assignment. Legacy snapshots can add weekly evidence.
    retained = Counter(key[:2] for key in old)
    available = Counter(key[:2] for key in new)
    if not retained <= available:
        raise ValueError("Finalized observations are missing from the staged generation.")
    by_id = {identity: key for key, (identity, _) in old.items()}
    if any((key in old and old[key] != fact) or by_id.get(fact[0], key) != key for key, fact in new.items()):
        raise ValueError(
            "Finalized attendance, work week or delivery changed. Reconcile the prior snapshot before publication."
        )


def project(folder: Path, config: Config, previous: Path | None) -> None:
    prior = b""
    if previous:
        source = previous / "apparel.db"
        check_finalized(source, folder / "apparel.db")
        last = observation(source, configuration(source))
        history = previous / HISTORY
        prior = history.read_bytes() if history.exists() else canonical(last) + b"\n"
        if json.loads(prior.splitlines()[-1]) != last:
            raise ValueError("Historical observation mismatch.")
    current = observation(folder / "apparel.db", config)
    if not prior or current != last:
        prior += canonical(current) + b"\n"
    with (folder / HISTORY).open("xb") as f:
        f.write(prior)
