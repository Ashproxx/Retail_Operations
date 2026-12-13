"""Offline sample-document retrieval with a manifest derived from the pinned world."""

import hashlib
import math
import re
from pathlib import Path

from app.core.exceptions import ComponentUnavailableError
from app.rag.contracts import Document, RagSettings
from app.rag.ingestion import chunk_document
from app.rag.pipeline import RagPipeline
from app.rag.store import ChromaStore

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
    for row in records:
        client = row["client_id"]
        base = dict(version=fingerprint, domain="client-support", access_tag=client, fixture=True)
        result.append(
            Document(
                document_id=row["id"],
                source="synthetic://world/" + row["id"],
                text=row["data"]["text"],
                **base,
            )
        )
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
    return result


class Knowledge:
    def __init__(self, path: Path, records: list[dict], fingerprint: str, *, initialize: bool = False):
        if not initialize and not (path / "chroma.sqlite3").is_file():
            raise ComponentUnavailableError("Index sample documents explicitly before retrieval.")
        self.expected = {
            c.chunk_id: c for doc in documents(records, fingerprint) for c in chunk_document(doc, SETTINGS)
        }
        self.store = ChromaStore(path, LexicalEmbedder(), "clients-" + fingerprint[:20])

    def close(self) -> None:
        # Older supported Chroma builds lack a public close method.
        close = getattr(self.store.client, "close", None)
        if close is not None:
            close()

    def index(self) -> int:
        return self.store.add(list(self.expected.values()))

    def query(self, question: str, client: str):
        outer = self

        class ScopedManifest:
            def count(self):
                return outer.store.count()

            def retrieve(self, query, access_tag, domain, top_k):
                if access_tag != client or domain != "client-support":
                    raise ValueError("Unexpected document scope.")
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
