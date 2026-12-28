"""Independent synthetic ticket and leave observations, retained by published revision."""

import json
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


def project(folder: Path, config: Config, previous: Path | None) -> None:
    prior = b""
    if previous:
        source = previous / "apparel.db"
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
