"""Isolated, synthetic FastAPI lab shared by Phase 6 evaluations. Never opens the live workspace."""

import hashlib
import os
import secrets
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.api.schemas import Role
from app.data_gen.generate import Config
from app.data_gen.seed import seed
from app.integration.config import RuntimeSettings
from app.main import create_app
from app.security.policy import Grant, TokenAuthenticator
from app.specialists.clients import Clients
from app.specialists.supervisor_contracts import Answer

MODEL = "qwen2.5:7b"
ROLES = tuple(Role)


@contextmanager
def lab(*, ollama=False):
    with supervisor_lab(ollama=ollama) as (ask, snapshot, _):
        yield ask, snapshot


@contextmanager
def supervisor_lab(*, ollama=False):
    with http_lab(ollama=ollama) as (api, tokens, snapshot):

        def ask(body, role=Role.ADMIN):
            response = api.post(
                "/api/supervisor/chat", json=body, headers={"Authorization": "Bearer " + tokens[role]}
            )
            response.raise_for_status()
            if response.headers.get("Cache-Control") != "no-store":
                raise RuntimeError("Expected uncached response")
            return Answer.model_validate(response.json())

        yield ask, snapshot, api.app.state.candidate_supervisor


@contextmanager
def http_lab(*, ollama=False):
    # Even if the operator's normal .env enables other services, isolate this process.
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("RETAILOPS_")}
    with patch.dict(os.environ, env, clear=True), TemporaryDirectory(prefix="retailops-phase6-") as folder:
        root = Path(folder)
        snapshot = root / "evidence.db"
        seed(snapshot, Config(date(2026, 12, 1), 2026, 12, operations_evidence=True), secrets.token_bytes(32))
        digest = hashlib.sha256(snapshot.read_bytes()).hexdigest()
        grants = {role.name.lower(): ["client-1"] for role in ROLES}
        knowledge = root / "knowledge"
        tool = Clients(snapshot, digest, grants)
        try:
            tool.index_documents(knowledge)
        finally:
            tool.close()
        settings = RuntimeSettings(
            _env_file=None,
            state_dir=root / "state",
            database_url=SecretStr("sqlite:///" + str(root / "app.db")),
            candidate_database=snapshot,
            candidate_sha256=digest,
            candidate_client_grants=grants,
            candidate_knowledge_dir=knowledge,
            llm_provider="deterministic",
            supervisor_provider="ollama" if ollama else "rules",
            ollama_url="http://127.0.0.1:11434",
            ollama_model=MODEL if ollama else "",
            llm_timeout_seconds=60,
        )
        tokens = {role: secrets.token_hex(32) for role in ROLES}
        with TestClient(create_app(settings)) as api:
            api.app.state.runtime.auth = TokenAuthenticator(
                [
                    Grant(
                        token_sha256=hashlib.sha256(token.encode()).hexdigest(),
                        principal_id=role.name.lower(),
                        role=role,
                        store_ids=["location-2"],
                    )
                    for role, token in tokens.items()
                ]
            )

            yield api, tokens, snapshot
        if hashlib.sha256(snapshot.read_bytes()).hexdigest() != digest:
            raise RuntimeError("Read-only evidence changed")
