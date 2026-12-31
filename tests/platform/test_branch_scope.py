"""Real disposable Git histories verify exact source pins and archive protection."""

import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

from app.api.schemas import Role
from app.security.policy import AccessDenied, Grant, TokenAuthenticator, authorize
from scripts.check_branch_scope import main, verify_sources

RECORDS = (
    "BRANCH_README.md",
    "BRANCH_DELIVERABLES.md",
    "docs/knowledge_graph/BRANCH_KNOWLEDGE_GRAPH.md",
    "docs/knowledge_graph/BRANCH_KNOWLEDGE_GRAPH.json",
)
ARCHIVE = Path("docs/integration/sources/agent/fixture")


def git(*args):
    return subprocess.check_output(["git", *args], text=True, stderr=subprocess.PIPE).strip()


def write(path, content):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def commit(message):
    git("add", ".")
    git("commit", "-qm", message)
    return git("rev-parse", "HEAD")


@pytest.fixture
def manifest(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    git("init", "-q")
    git("config", "user.email", "fixture@example.invalid")
    git("config", "user.name", "Scope test fixture")
    git("config", "commit.gpgsign", "false")
    write("README.md", "Disposable fixture only\n")
    base = commit("base")
    write("app/policy.py", "original policy\n")
    write("app/tools.py", "original tools\n")
    write("tests/security.py", "original security test\n")
    for record in RECORDS:
        write(record, "original " + record + "\n")
    source = commit("source")
    for record in RECORDS:
        write(ARCHIVE / record, Path(record).read_text(encoding="utf-8"))
    write("app/policy.py", "reviewed policy\n")
    reviewed = commit("reviewed evolution and archived records")
    return {
        "base": base,
        "sources": [{"branch": "agent/fixture", "sha": source}],
        "amendments": [
            {
                "source_sha": source,
                "path": "app/policy.py",
                "commit": reviewed,
                "reason": "Explicitly reviewed fixture change",
            }
        ],
    }


@pytest.mark.parametrize("branch", ["phase-1", "phase-2", "phase-3", "phase-7"])
def test_phase_ci_checks_the_pinned_sources(manifest, monkeypatch, branch):
    git("branch", "-m", branch)
    write("docs/integration/APPROVED_SOURCES.json", json.dumps(manifest))
    monkeypatch.setattr(sys, "argv", ["check_branch_scope.py", "--ci"])
    main()
    write("app/tools.py", "unreviewed change\n")
    with pytest.raises(SystemExit, match="source implementation changed"):
        main()


def test_ci_rejects_unapproved_phase_name(manifest, monkeypatch):
    git("branch", "-m", "phase-10")
    monkeypatch.setattr(sys, "argv", ["check_branch_scope.py", "--ci"])
    with pytest.raises(SystemExit, match="approved integration candidate only"):
        main()


def test_reviewed_ancestor_allows_only_its_exact_file(manifest):
    assert verify_sources(manifest) == 1


def test_legacy_manifest_still_requires_original_sources(manifest):
    manifest.pop("amendments")
    write("app/policy.py", "original policy\n")
    assert verify_sources(manifest) == 0


@pytest.mark.parametrize("path", ["app/policy.py", "app/tools.py", "tests/security.py"])
def test_unreviewed_edits_to_amended_and_original_files_fail(manifest, path):
    write(path, "unreviewed edit\n")
    with pytest.raises(SystemExit, match="source implementation changed"):
        verify_sources(manifest)


def test_removed_implementation_fails(manifest):
    Path("app/policy.py").unlink()
    with pytest.raises(SystemExit, match="source implementation changed"):
        verify_sources(manifest)


@pytest.mark.parametrize("remove", [False, True])
def test_archives_remain_immutable(manifest, remove):
    record = ARCHIVE / RECORDS[0]
    if remove:
        record.unlink()
    else:
        write(record, "changed archive\n")
    with pytest.raises(SystemExit, match="branch record archive differs"):
        verify_sources(manifest)


@pytest.mark.parametrize("target", ["base", "source", "amendment"])
def test_unmerged_ancestry_fails(manifest, target):
    # A valid commit object with no parent is not part of the checked-out history.
    unrelated = git("commit-tree", "HEAD^{tree}", "-m", "unrelated fixture history")
    if target == "base":
        manifest["base"] = unrelated
    elif target == "source":
        manifest["sources"][0]["sha"] = unrelated
    else:
        manifest["amendments"][0]["commit"] = unrelated
    with pytest.raises(subprocess.CalledProcessError):
        verify_sources(manifest)


@pytest.mark.parametrize("invalid", ["unknown", "duplicate", "undocumented"])
def test_amendments_cannot_silently_broaden_scope(manifest, invalid):
    amendment = manifest["amendments"][0]
    if invalid == "unknown":
        manifest["amendments"].append({**amendment, "path": "app/nonexistent.py"})
    elif invalid == "duplicate":
        manifest["amendments"].append(dict(amendment))
    else:
        amendment["reason"] = " "
    with pytest.raises(SystemExit, match="amendment"):
        verify_sources(manifest)


def test_grant_accessor_cannot_mutate_server_owned_authorization():
    token = "scope-test-synthetic-token-with-at-least-32-characters"
    auth = TokenAuthenticator(
        [
            Grant(
                token_sha256=hashlib.sha256(token.encode()).hexdigest(),
                principal_id="fixture",
                role=Role.SUPPORT_AGENT,
                store_ids=["store-a"],
            )
        ]
    )
    snapshot = auth.grants()
    snapshot[0].role = Role.ADMIN
    snapshot[0].store_ids.append("store-b")
    context = auth.authenticate(token, "fixture-session")
    assert context.role == Role.SUPPORT_AGENT
    assert context.store_ids == ["store-a"]
    assert auth.grants()[0].store_ids == ["store-a"]
    with pytest.raises(AccessDenied):
        authorize(context, "support.read", "store-b")
