"""Offline sample-document retrieval with a manifest derived from the pinned world."""

import hashlib
import math
import re
from datetime import date
from pathlib import Path

from app.core.exceptions import ComponentUnavailableError
from app.rag.contracts import Document, Hit, RagSettings
from app.rag.ingestion import chunk_document
from app.rag.pipeline import RagPipeline
from app.rag.store import ChromaStore
from app.specialists.client_documents import ClientDocument, cite, policy, resolve_topic
from app.specialists.contracts import EvidenceRow, Finding, Source

SETTINGS = RagSettings(top_k=4, min_similarity=0.15, min_query_coverage=0.5)


class LexicalEmbedder:
    """Deterministic token hashing baseline, not a pretrained semantic model."""

    identity = "synthetic-client-lexical-sha256-256-v1"

    def encode(self, texts: list[str]) -> list[list[float]]:
        result = []
        for text in texts:
            vector = [0.0] * 256
            for word in re.findall(r"[a-z0-9]+", text.lower()):
                index = int.from_bytes(hashlib.sha256(word.encode()).digest()[:4], "big") % 256
                vector[index] += 1
            norm = math.sqrt(sum(v * v for v in vector)) or 1
            result.append([v / norm for v in vector])
        return result


def documents(records: list[dict], fingerprint: str) -> list[Document]:
    result = []
    sampled = set()
    for row in records:
        client = row["client_id"]
        if not client:
            raise ValueError("A client document requires an owner.")
        base = dict(version=fingerprint, domain="client-support", access_tag=client, fixture=True)
        result.append(
            Document(
                document_id=row["id"],
                source="synthetic://world/" + row["id"],
                text=row["data"]["text"],
                **base,
            )
        )
        if client in sampled:
            continue
        sampled.add(client)
        result.append(
            Document(
                document_id="sample-sop-" + client,
                source="synthetic://samples/sop/" + client,
                text=f"SYNTHETIC DEMO SOP for {client}. Stock mismatch support triage: compare SKU, store, timestamp and ledger evidence before proposing a correction. Escalate overdue support tickets for review. Never promise a resolution date without verified evidence. Outbound client updates require human approval; approval does not send a message.",
                **base,
            )
        )
        result.append(
            Document(
                document_id="sample-email-" + client,
                source="synthetic://samples/email/" + client,
                text=f"SYNTHETIC UNSENT EMAIL EXAMPLE for {client}, not communication history. Thank you for reporting the stock mismatch. We acknowledge the reported issue. A reviewer must verify the ticket evidence and agree next steps before sending a response. No resolution or delivery date has been confirmed.",
                **base,
            )
        )
    if len({item.document_id for item in result}) != len(result):
        raise ValueError("Duplicate source identity.")
    return result


class Knowledge:
    def __init__(self, path: Path, records: list[dict], fingerprint: str, *, initialize: bool = False):
        if not initialize and not (path / "chroma.sqlite3").is_file():
            raise ComponentUnavailableError("Index sample documents explicitly before retrieval.")
        docs = documents(records, fingerprint)
        catalog = {row["id"]: ClientDocument.model_validate(row["data"]) for row in records}
        self.by_client = {}
        for doc in docs:
            if doc.document_id not in catalog:
                category = "sop" if doc.document_id.startswith("sample-sop-") else "example"
                catalog[doc.document_id] = ClientDocument(title=doc.source, category=category, text=doc.text)
            self.by_client.setdefault(doc.access_tag, {})[doc.document_id] = catalog[doc.document_id]
        self.expected = {c.chunk_id: c for doc in docs for c in chunk_document(doc, SETTINGS)}
        self.store = ChromaStore(path, LexicalEmbedder(), "clients-" + fingerprint[:20])

    def close(self) -> None:
        # Older supported Chroma builds lack a public close method.
        close = getattr(self.store.client, "close", None)
        if close is not None:
            close()

    def index(self) -> int:
        return self.store.add(list(self.expected.values()))

    def _policy_hits(self, query: str, client: str, allowed: dict[str, str]):
        """Fetch eligible clauses by ID. Approximate search can omit a current revision."""
        ids = [
            key
            for key, chunk in self.expected.items()
            if chunk.access_tag == client
            and chunk.document_id in allowed
            and allowed[chunk.document_id] in chunk.text
        ]
        if not ids:
            return [], 0
        records = self.store.collection.get(
            ids=ids,
            where={"$and": [{"access_tag": client}, {"domain": "client-support"}]},
            include=["documents", "metadatas"],
        )
        vector = self.store.embedder.encode([query])[0]
        hits = []
        for key, text, meta in zip(records["ids"], records["documents"], records["metadatas"], strict=True):
            chunk = self.expected[key]
            if text != chunk.text or meta != chunk.model_dump(exclude={"text", "chunk_id"}):
                continue
            # Score verified text with the same normalized lexical vectors as the index.
            embedding = self.store.embedder.encode([text])[0]
            similarity = sum(x * y for x, y in zip(vector, embedding, strict=True))
            hits.append(Hit(chunk=chunk, similarity=min(1.0, similarity)))
        return hits, len(ids) - len(hits)

    def query(self, question: str, client: str, *, allowed: dict[str, str] | None = None):
        outer = self

        class ScopedManifest:
            def count(self):
                return outer.store.count()

            def retrieve(self, query, access_tag, domain, top_k):
                if access_tag != client or domain != "client-support":
                    raise ValueError("Unexpected document scope.")
                if allowed is not None:
                    return outer._policy_hits(query, client, allowed)
                hits, rejected = outer.store.retrieve(query, access_tag, domain, top_k)
                accepted = []
                for hit in hits:
                    expected = outer.expected.get(hit.chunk.chunk_id)
                    if expected is None or hit.chunk != expected or expected.access_tag != client:
                        rejected += 1
                    else:
                        accepted.append(hit)
                return accepted, rejected

        return RagPipeline(ScopedManifest(), SETTINGS).query(
            question, access_tag=client, domain="client-support"
        )

    def evidence(
        self, question: str, client: str, as_of: date, sources: dict, alerts: list, limits: list
    ) -> list[EvidenceRow]:
        topic = resolve_topic(question)
        if not topic:
            limits.append("The question does not match a supported policy clause.")
            return []
        scoped = self.by_client.get(client, {})
        decision = policy(scoped, topic, as_of)
        if decision.status != "current":
            if decision.evidence:
                refs = [cite(sources, key, scoped[key]) for key in decision.evidence]
                alerts.append(
                    Finding(
                        code=decision.status,
                        message=(
                            (
                                "Current policy sources conflict. Ask the policy owner to verify the duration and whether retention starts at opening or closure."
                                if topic.value == "ticket retention period"
                                else "Current policy sources conflict. Ask a reviewer to reconcile them before answering."
                            )
                            if decision.status == "conflicting_policy"
                            else "The matching policy has expired. Obtain a current revision before answering."
                        ),
                        sources=refs,
                    )
                )
            return []
        answer = self.query(topic.value, client, allowed=decision.evidence)
        limits.extend(answer.warnings)
        rows = []
        for hit in answer.sources:
            c = hit.chunk
            quote = decision.evidence.get(c.document_id)
            if (
                c != self.expected.get(c.chunk_id)
                or c.access_tag != client
                or not quote
                or quote not in c.text
            ):
                continue
            key = "document:" + c.chunk_id
            start = c.text.index(quote)
            doc = scoped[c.document_id]
            sources[key] = Source(record_ids=[c.document_id, c.chunk_id], description=c.source)
            rows.append(
                EvidenceRow(
                    kind="quotation",
                    fields={
                        "text": quote,
                        "document_id": c.document_id,
                        "version": c.version,
                        "revision": doc.revision,
                        "chunk_id": c.chunk_id,
                        "content_hash": c.content_hash,
                        "start": start,
                        "end": start + len(quote),
                        "effective_on": doc.effective_on.isoformat() if doc.effective_on else None,
                        "expires_on": doc.expires_on.isoformat() if doc.expires_on else None,
                    },
                    sources=[key],
                )
            )
        if not rows:
            limits.append("No matching current quotation passed index and source validation.")
        return rows
