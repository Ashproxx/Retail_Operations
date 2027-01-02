"""Interpret dated, pinned client records. Only explicit clauses can answer policy questions."""

import re
from dataclasses import dataclass
from datetime import date
from typing import Literal

from pydantic import Field, model_validator

from app.rag.ingestion import clean
from app.specialists.contracts import EvidenceRow, Source, Strict
from app.specialists.interpretation import Topic, faq_topic


class ClientDocument(Strict):
    title: str = Field(min_length=1, max_length=200)
    text: str = Field(min_length=1, max_length=200000)
    category: Literal["agreement", "policy", "minutes", "sop", "example"] = "agreement"
    revision: int = Field(default=1, ge=1)
    effective_on: date | None = None
    expires_on: date | None = None
    project_id: str | None = Field(default=None, pattern=r"^project-\d+$")

    @model_validator(mode="after")
    def valid(self):
        if not self.text.strip():
            raise ValueError("Empty document.")
        if self.expires_on and (not self.effective_on or self.expires_on <= self.effective_on):
            raise ValueError("Invalid source date range.")
        if self.category in {"policy", "minutes"} and not self.effective_on:
            raise ValueError("Policies and minutes require a date.")
        if self.project_id and self.category != "minutes":
            raise ValueError("Only minutes may be project specific.")
        return self

    def state(self, as_of: date) -> str:
        if self.effective_on and self.effective_on > as_of:
            return "future"
        if self.expires_on and self.expires_on <= as_of:
            return "expired"
        return "active"


# Keep the vocabulary small. A keyword overlap with an email or minutes is never a policy.
DURATION = r"\d+ (?:minutes?|hours?|days?|weeks?|months?|years?)"
CLAUSES = {
    Topic.SUPPORT_TARGET: "High priority support target: " + DURATION,
    Topic.APPROVAL: r"Outbound updates [^.]+",
    Topic.TRIAGE: r"Stock mismatch support triage: [^.]+",
    Topic.RETENTION: "Ticket retention period: " + DURATION,
    Topic.ESCALATION: r"Overdue ticket escalation: [^.]+",
}


def resolve_topic(question: str) -> Topic | None:
    text = " ".join(re.sub(r"[-?!.,']", " ", question.casefold()).split())
    if re.search(r"\b(?:client|project|ticket|location|sku) ?\d+\b", text):
        return None
    return next((topic for topic in CLAUSES if topic.value == text), None) or faq_topic(text)


@dataclass(frozen=True)
class Decision:
    status: str
    evidence: dict[str, str]


def policy(documents: dict[str, ClientDocument], topic: Topic, as_of: date) -> Decision:
    """Inspect all scoped revisions, even if the index omits a conflicting document."""
    active, expired = {}, {}
    values = set()
    unresolved = False
    pattern = re.compile(r"(?:^|(?<=\. ))(" + CLAUSES[topic] + r"(?:\.(?= |$)|$))", re.I)
    for key, doc in documents.items():
        if doc.category not in {"agreement", "policy", "sop"} or doc.state(as_of) == "future":
            continue
        # A heading or bullet can start a clause. Keep the exact punctuation for citations.
        matches = []
        for line in doc.text.splitlines():
            text = re.sub(r"^(?:[-*•]|\d+[.)])\s+", "", clean(line))
            matches.extend(pattern.findall(text))
            # A differently worded, current retention rule may qualify or contradict
            # the indexed clause. Do not silently discard it or quote it as canonical.
            if topic == Topic.RETENTION and doc.state(as_of) != "expired":
                residual = pattern.sub("", text)
                for sentence in re.split(r"[.!?]", residual):
                    if re.search(r"\btickets?\b", sentence, re.I) and (
                        re.search(
                            r"\b(?:retention|retain\w*|kept|delet\w*|purg\w*|archiv\w*)\b", sentence, re.I
                        )
                        or (
                            re.search(r"\b(?:keep|stored?)\b", sentence, re.I)
                            and re.search(DURATION, sentence, re.I)
                        )
                    ):
                        active[key] = sentence.strip()
                        unresolved = True
        if not matches:
            continue
        if doc.state(as_of) == "expired":
            expired[key] = matches[0]
        else:
            active.setdefault(key, matches[0])
            values.update(text.removesuffix(".").casefold() for text in matches)
    if not active:
        return Decision("expired_policy" if expired else "unsupported_policy", expired)
    if unresolved or len(values) > 1:
        return Decision("conflicting_policy", active)
    return Decision("current", active)


def cite(sources: dict, key: str, doc: ClientDocument) -> str:
    ref = "document:" + key
    sources[ref] = Source(
        record_ids=[key], description=f"synthetic://world/{key} · {doc.title} · revision {doc.revision}"
    )
    return ref


def history_rows(documents, mode, as_of, project_id, sources):
    rows = []
    for key, doc in sorted(
        documents.items(), key=lambda pair: (pair[1].effective_on or date.min, pair[0]), reverse=True
    ):
        if doc.state(as_of) == "future":
            continue
        fields = {
            "document_id": key,
            "revision": doc.revision,
            "effective_on": str(doc.effective_on) if doc.effective_on else None,
        }
        if mode == "agreement_history" and doc.category == "agreement":
            fields.update(
                expires_on=str(doc.expires_on) if doc.expires_on else None,
                state=doc.state(as_of) if doc.effective_on else "undated",
                text=doc.text,
            )
            rows.append(
                EvidenceRow(kind="agreement_revision", fields=fields, sources=[cite(sources, key, doc)])
            )
        if mode != "meetings" or doc.category != "minutes" or (project_id and doc.project_id != project_id):
            continue
        ref = cite(sources, key, doc)
        fields["project_id"] = doc.project_id
        for number, line in enumerate(doc.text.splitlines(), 1):
            if match := re.fullmatch(r"Summary:\s+(\S.*)", line):
                rows.append(
                    EvidenceRow(
                        kind="meeting_summary",
                        fields={**fields, "line": number, "text": match[1]},
                        sources=[ref],
                    )
                )
            elif match := re.fullmatch(r"- \[([ xX])\] ([^|]+) \| (\d{4}-\d{2}-\d{2}) \| (\S.*)", line):
                try:
                    due = date.fromisoformat(match[3])
                except ValueError:
                    continue
                if not match[2].strip():
                    continue
                done = match[1] != " "
                rows.append(
                    EvidenceRow(
                        kind="meeting_action",
                        fields={
                            **fields,
                            "line": number,
                            "text": match[4],
                            "owner": match[2].strip(),
                            "due_on": due.isoformat(),
                            "recorded_done": done,
                            "action_status": "completed" if done else "unverified",
                            "past_due_at_snapshot": not done and due < as_of,
                        },
                        sources=[ref],
                    )
                )
    return rows


def meeting_selection(rows: list[EvidenceRow], request: str) -> list[EvidenceRow]:
    """For action queries, compare revisions of the same dated action without dropping their citations."""
    text = request.casefold()
    if re.search(r"\b(?:last|latest|most recent) meeting\b", text):
        latest = max((r.fields["effective_on"] for r in rows if r.fields.get("effective_on")), default=None)
        rows = [r for r in rows if latest and r.fields["effective_on"] == latest]
    if "action" not in text or "summar" in text or "minutes" in text:
        return rows

    grouped = {}
    for row in rows:
        if row.kind != "meeting_action":
            continue
        key = tuple(row.fields[k] for k in ("project_id", "effective_on", "owner", "due_on", "text"))
        grouped.setdefault(key, []).append(row)
    selected = []
    for group in grouped.values():
        current = max(group, key=lambda row: row.fields["revision"])
        states = {
            row.fields["recorded_done"]
            for row in group
            if row.fields["revision"] == current.fields["revision"]
        }
        fields = current.fields.copy()
        if len(states) > 1:
            fields.update(action_status="conflicting", recorded_done=None, past_due_at_snapshot=None)
        if (
            re.search(r"\b(?:pending|open|outstanding|unfinished)\b", text)
            and fields["recorded_done"] is True
        ):
            continue
        if re.search(r"\b(?:done|completed|finished)\b", text) and fields["recorded_done"] is not True:
            continue
        selected.append(
            EvidenceRow(
                kind="meeting_action",
                fields=fields,
                sources=sorted({ref for row in group for ref in row.sources}),
            )
        )
    return selected
