"""Client drafts with scoped review, optimistic versions and atomic revision audit."""

import hashlib
import json
import os
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from fastapi import HTTPException

from app.api.schemas import AuditEvent, RequestContext
from app.business.store import connect, migrate, now, record
from app.security.integrity import canonical
from app.security.policy import AccessDenied
from app.specialists.clients import APPROVAL_ROLES, CLIENT_ROLES, DRAFT_ROLES, Clients
from app.specialists.drafts import email_body, verified_draft
from app.specialists.inbox_contracts import CreateDraft, DispatchDraft, EditDraft, ReconcileDraft, ReviewDraft
from app.specialists.outbox import Delivery

PURPOSE = "synthetic-client-inbox-v1"


def initialize(path: Path) -> None:
    path = path.resolve()
    if path.exists():
        raise FileExistsError("An inbox target must be new; never adopt an existing database.")
    path.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".client-inbox-", dir=path.parent) as staging:
        pending = Path(staging) / "pending.db"
        migrate(pending)
        with connect(pending, write=True) as db:
            db.execute("CREATE TABLE client_inbox_meta(purpose TEXT PRIMARY KEY)")
            db.execute("INSERT INTO client_inbox_meta VALUES(?)", (PURPOSE,))
        os.link(pending, path)


class Inbox:
    def __init__(self, path: Path, clients: Clients, audit):
        self.path, self.clients, self.audit = path.resolve(), clients, audit
        if self.path == clients.path:
            raise ValueError("Inbox must be separate from the read-only candidate.")
        with connect(self.path) as db:
            values = [r[0] for r in db.execute("SELECT purpose FROM client_inbox_meta")]
            if values != [PURPOSE]:
                raise ValueError("Initialize a dedicated client inbox explicitly.")
        self.verify()

    def _scope(self, ctx, client, roles=CLIENT_ROLES):
        self.clients.authorize(ctx, client, roles)

    def _get(self, db, ctx, identity):
        item = record(
            db.execute(
                "SELECT * FROM business_records WHERE id=? AND kind='client_draft'", (identity,)
            ).fetchone()
        )
        if item is None:
            raise HTTPException(404, "Draft is not available in your scope.")
        self._scope(ctx, item["store_id"])
        return item

    def get(self, ctx: RequestContext, identity: str) -> dict:
        with connect(self.path) as db:
            return self._get(db, ctx, identity)

    def page(
        self, ctx, client: str, *, limit: int = 25, before: int | None = None, snapshot: int | None = None
    ) -> dict:
        self._scope(ctx, client)
        if not 1 <= limit <= 100 or any(v is not None and v < 0 for v in (before, snapshot)):
            raise ValueError("Invalid page bounds.")
        with connect(self.path) as db:
            ceiling = db.execute(
                "SELECT COALESCE(MAX(h.sequence),0) FROM business_history h JOIN business_records r ON r.id=h.id WHERE h.version=1 AND r.kind='client_draft' AND r.store_id=?",
                (client,),
            ).fetchone()[0]
            watermark = min(ceiling, snapshot) if snapshot is not None else ceiling
            boundary = before if before is not None else watermark + 1
            rows = db.execute(
                "SELECT r.*, h.sequence AS cursor FROM business_history h JOIN business_records r ON r.id=h.id WHERE h.version=1 AND r.kind='client_draft' AND r.store_id=? AND h.sequence<=? AND h.sequence<? ORDER BY h.sequence DESC LIMIT ?",
                (client, watermark, boundary, limit + 1),
            ).fetchall()
            items = [record(r) for r in rows[:limit]]
            total = db.execute(
                "SELECT COUNT(*) FROM business_history h JOIN business_records r ON r.id=h.id WHERE h.version=1 AND r.kind='client_draft' AND r.store_id=? AND h.sequence<=?",
                (client, watermark),
            ).fetchone()[0]
            return {
                "items": items,
                "total": total,
                "snapshot": watermark,
                "next_before": items[-1]["cursor"] if len(rows) > limit else None,
            }

    def history(self, ctx, identity: str, *, after: int = 0, limit: int = 25) -> dict:
        if after < 0 or not 1 <= limit <= 100:
            raise ValueError("Invalid history bounds.")
        with connect(self.path) as db:
            item = self._get(db, ctx, identity)
            rows = db.execute(
                "SELECT * FROM business_history WHERE id=? AND version>? ORDER BY version LIMIT ?",
                (identity, after, limit),
            ).fetchall()
            return {
                "items": [dict(r) | {"snapshot": json.loads(r["snapshot"])} for r in rows],
                "total": item["version"],
            }

    def _receipt(self, db, ctx, operation, digest):
        receipt = db.execute(
            "SELECT digest,response FROM business_receipts WHERE actor=? AND operation=?",
            (ctx.principal_id, str(operation)),
        ).fetchone()
        if receipt:
            if receipt["digest"] != digest:
                raise HTTPException(409, "Operation ID was already used for different input.")
            response = json.loads(receipt["response"])
            self._scope(ctx, response["store_id"])
            self._event(ctx, "replayed", response)
            return response
        return None

    def _event(self, ctx, status, item):
        evidence = item["data"]["evidence"]
        records = sorted({r for source in evidence["sources"].values() for r in source["record_ids"]})
        self.audit(
            AuditEvent(
                request_id=ctx.request_id,
                session_id=ctx.session_id,
                user_role=ctx.role,
                actor_id=ctx.principal_id,
                tools_called=["clients.inbox"],
                subject_ids=[item["id"]],
                documents_retrieved=records,
                confidence=0,
                latency_ms=0,
                final_status=status,
            )
        )

    def _persist(self, db, ctx, item, reason, operation, digest):
        previous = db.execute(
            "SELECT snapshot FROM business_history WHERE id=? ORDER BY version DESC LIMIT 1", (item["id"],)
        ).fetchone()
        anchor = json.loads(previous[0])["hash"] if previous else "0" * 64
        payload = {"record": item, "actor": ctx.principal_id, "reason": reason, "previous_hash": anchor}
        revision = payload | {"hash": hashlib.sha256(canonical(payload)).hexdigest()}
        db.execute(
            "INSERT INTO business_history(id,version,actor,reason,at,snapshot) VALUES(?,?,?,?,?,?)",
            (item["id"], item["version"], ctx.principal_id, reason, item["updated_at"], json.dumps(revision)),
        )
        db.execute(
            "INSERT INTO business_receipts VALUES(?,?,?,?)",
            (ctx.principal_id, str(operation), digest, json.dumps(item)),
        )
        # The transactional history is the commit authority. This additional file event means prepared, not committed.
        self._event(ctx, "prepared", item)
        return item

    def create(self, ctx: RequestContext, body: CreateDraft) -> dict:
        self._scope(ctx, body.query.client_id, DRAFT_ROLES)
        digest = hashlib.sha256(canonical(["create", body.model_dump(mode="json")])).hexdigest()
        with connect(self.path, write=True) as db:
            retry = self._receipt(db, ctx, body.operation_id, digest)
            if retry:
                return retry
            result = self.clients.run(ctx, body.query)
            drafts = [r for r in result.rows if r.kind == "draft"]
            if (
                result.status != "success"
                or len(drafts) != 1
                or not verified_draft(result, body.query.project_id, body.query.tone)
            ):
                raise HTTPException(409, "Insufficient verified evidence to save this draft.")
            stamp, identity = now(), str(uuid4())
            data = {
                "recipient": body.recipient,
                "status": "pending",
                "delivery_status": "not_sent",
                "created_by": ctx.principal_id,
                "subject": drafts[0].fields["subject"],
                "body": email_body(drafts[0].fields["body"]) if body.recipient else drafts[0].fields["body"],
                "tone": body.query.tone,
                "reviewer_notes": drafts[0].fields["reviewer_notes"],
                "human_edited": False,
                "reviewed_by": None,
                "evidence": result.model_dump(mode="json"),
            }
            item = {
                "id": identity,
                "kind": "client_draft",
                "store_id": body.query.client_id,
                "source": "SYNTHETIC",
                "version": 1,
                "data": data,
                "created_at": stamp,
                "updated_at": stamp,
            }
            db.execute(
                "INSERT INTO business_records VALUES(?,?,?,?,?,?,?,?)",
                (identity, item["kind"], item["store_id"], item["source"], 1, json.dumps(data), stamp, stamp),
            )
            return self._persist(
                db, ctx, item, "Create an unsent evidence-backed draft", body.operation_id, digest
            )

    def change(self, ctx: RequestContext, identity: str, body: EditDraft | ReviewDraft) -> dict:
        action = "edit" if isinstance(body, EditDraft) else "review"
        fields = body.model_dump(mode="json")
        if isinstance(body, EditDraft) and "recipient" not in body.model_fields_set:
            fields.pop("recipient")
        digest = hashlib.sha256(canonical([action, identity, fields])).hexdigest()
        with connect(self.path, write=True) as db:
            item = self._get(db, ctx, identity)
            owner = item["data"]["created_by"] == ctx.principal_id
            if isinstance(body, EditDraft) or body.decision == "withdrawn":
                self._scope(ctx, item["store_id"], DRAFT_ROLES)
                if not owner:
                    raise AccessDenied("Only the author may edit or withdraw this draft.")
            else:
                self._scope(ctx, item["store_id"], APPROVAL_ROLES)
                if owner:
                    raise AccessDenied("A different authorized reviewer must decide this draft.")
            retry = self._receipt(db, ctx, body.operation_id, digest)
            if retry:
                return retry
            data = item["data"]
            reopen = (
                isinstance(body, EditDraft)
                and body.reopen
                and data["status"] == "approved"
                and data["delivery_status"] in {"not_sent", "local"}
            )
            if item["version"] != body.expected_version or (data["status"] != "pending" and not reopen):
                raise HTTPException(409, "Draft changed or is already decided; reload before reviewing.")
            if isinstance(body, EditDraft):
                data.update(
                    subject=body.subject,
                    body=body.body,
                    human_edited=True,
                    status="pending",
                    delivery_status="not_sent",
                    reviewed_by=None,
                    reviewed_at=None,
                )
                if "recipient" in body.model_fields_set:
                    data["recipient"] = body.recipient
            else:
                data.update(status=body.decision, reviewed_by=ctx.principal_id, reviewed_at=now())
            return self._revise(db, ctx, item, body.reason, body.operation_id, digest)

    def _revise(self, db, ctx, item, reason, operation, digest):
        item["version"] += 1
        item["updated_at"] = now()
        db.execute(
            "UPDATE business_records SET data=?,version=?,updated_at=? WHERE id=?",
            (json.dumps(item["data"]), item["version"], item["updated_at"], item["id"]),
        )
        return self._persist(db, ctx, item, reason, operation, digest)

    def dispatch(self, ctx, identity, body: DispatchDraft):
        digest = hashlib.sha256(canonical(["dispatch", identity, body.model_dump(mode="json")])).hexdigest()
        with connect(self.path, write=True) as db:
            item = self._get(db, ctx, identity)
            data = item["data"]
            self._scope(ctx, item["store_id"], APPROVAL_ROLES)
            if data["created_by"] == ctx.principal_id:
                raise AccessDenied("A different authorized reviewer must release this message.")
            retry = self._receipt(db, ctx, body.operation_id, digest)
            if retry:
                return item
            if (
                item["version"] != body.expected_version
                or data["status"] != "approved"
                or data["reviewed_by"] != ctx.principal_id
                or data["delivery_status"] not in {"not_sent", "local"}
            ):
                raise HTTPException(
                    409, "The approving reviewer must select the current unsent approved version."
                )
            latest = db.execute(
                "SELECT snapshot FROM business_history WHERE id=? ORDER BY version DESC LIMIT 1", (identity,)
            ).fetchone()
            if not latest or json.loads(latest[0])["record"] != item:
                raise HTTPException(409, "Saved draft differs from its approved history.")
            if body.delivery == "local":
                if data["delivery_status"] == "local":
                    return item
                data["delivery_status"] = "local"
                return self._revise(
                    db, ctx, item, "Retain approved draft in local outbox", body.operation_id, digest
                )
            delivery = Delivery.local()
            message = delivery.prepare(data)
            data["message_id"] = f"<{item['id']}.v{item['version']}@retailops.invalid>"
            message["Message-ID"] = data["message_id"]
            # Commit a unique reservation before SMTP. A crash or lost reply must never auto-retry.
            data["delivery_status"] = "sending"
            self._revise(db, ctx, item, "Reserve approved Gmail delivery", body.operation_id, digest)
        try:
            delivery.send(message)
            outcome = "sent"
        except Exception:
            # SMTP errors can contain private message text or server responses.
            outcome = "uncertain"
        with connect(self.path, write=True) as db:
            current = self._get(db, ctx, identity)
            if current != item:
                raise HTTPException(409, "Delivery needs manual reconciliation.")
            current["data"]["delivery_status"] = outcome
            return self._revise(db, ctx, current, "Gmail delivery " + outcome, uuid4(), digest)

    def reconcile(self, ctx, identity: str, body: ReconcileDraft):
        """Record independently verified transport evidence. Both outcomes remain locked against replay."""
        digest = hashlib.sha256(canonical(["reconcile", identity, body.model_dump(mode="json")])).hexdigest()
        with connect(self.path, write=True) as db:
            item = self._get(db, ctx, identity)
            data = item["data"]
            self._scope(ctx, item["store_id"], APPROVAL_ROLES)
            if data["created_by"] == ctx.principal_id:
                raise AccessDenied("A separate authorized reviewer must confirm delivery evidence.")
            if self._receipt(db, ctx, body.operation_id, digest):
                return item
            if (
                item["version"] != body.expected_version
                or data["status"] != "approved"
                or data["delivery_status"] not in {"uncertain", "sending"}
            ):
                raise HTTPException(409, "Select the current version of an unresolved delivery.")
            if data["delivery_status"] == "sending" and (
                datetime.fromisoformat(now()) - datetime.fromisoformat(item["updated_at"])
                < timedelta(minutes=15)
            ):
                raise HTTPException(
                    409, "Delivery may still be in progress. Check the provider before reconciling."
                )
            latest = db.execute(
                "SELECT snapshot FROM business_history WHERE id=? ORDER BY version DESC LIMIT 1", (identity,)
            ).fetchone()
            if not latest or json.loads(latest[0])["record"] != item:
                raise HTTPException(409, "Saved draft differs from its approved history.")
            data["delivery_status"] = "sent" if body.outcome == "server_accepted" else "confirmed_failed"
            data["reconciliation"] = {
                "outcome": body.outcome,
                "reference": body.evidence_reference,
                "reviewer": ctx.principal_id,
                "at": now(),
            }
            return self._revise(
                db, ctx, item, "Delivery evidence reviewed — " + body.outcome, body.operation_id, digest
            )

    def verify(self) -> dict:
        count = 0
        with connect(self.path) as db:
            for row in db.execute("SELECT * FROM business_records"):
                item = record(row)
                if item["kind"] != "client_draft":
                    raise ValueError("Unexpected record in dedicated client inbox.")
                previous, latest = "0" * 64, None
                history = db.execute(
                    "SELECT * FROM business_history WHERE id=? ORDER BY version", (item["id"],)
                ).fetchall()
                for version, revision in enumerate(history, 1):
                    payload = json.loads(revision["snapshot"])
                    digest = payload.pop("hash")
                    if (
                        digest != hashlib.sha256(canonical(payload)).hexdigest()
                        or payload["previous_hash"] != previous
                        or revision["version"] != version
                        or payload["record"]["version"] != version
                        or payload["actor"] != revision["actor"]
                        or payload["reason"] != revision["reason"]
                        or payload["record"]["updated_at"] != revision["at"]
                    ):
                        raise ValueError("Client inbox history integrity failure.")
                    previous, latest = digest, payload["record"]
                    count += 1
                if latest != item:
                    raise ValueError("Client inbox snapshot differs from immutable history.")
        return {"valid": True, "revisions": count}
