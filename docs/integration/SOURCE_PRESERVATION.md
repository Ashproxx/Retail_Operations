# Source preservation and reviewed evolution

`python scripts/check_branch_scope.py --ci` still verifies the original base and all
11 source commits are ancestors of HEAD. Every protected source implementation and
test must match its pinned Git blob. The four archived branch records per source
must remain byte-identical after Git's normal working-tree normalization.

The original snapshot rule predates the authorized multi-agent and password-session
work. One source file evolved: `app/security/policy.py`, in checkpoint
`7fa9bc70d92c769e43096a4768de4d6bb653efce`. Its only change from the original security
source is `TokenAuthenticator.grants()`, an internal accessor returning a tuple of
deep copies. It supports server-owned session provisioning; it does not change
authentication, token expiry, role permissions, store scope or tool authorization.

The `amendments` entry in `APPROVED_SOURCES.json` pins that exact file at that exact
ancestor commit. This is not a wildcard exemption: subsequent edits or deletion
still fail, as do changes to any other protected source or archived record. Each
future amendment needs its original source SHA, path, reviewed ancestor commit and
explanation. Unknown paths, duplicate amendments and missing ancestry fail closed.
The original approval field describes the historical integration decision; adding
an amendment does not grant permission to change or merge main.

The guard recognizes `codex/black-silver-ui` for local checks and a detached HEAD
with `--ci` for pull-request checkouts. Collaborators can run the guard on the shared
branch; pull-request validation also works when GitHub checks out a merge commit.

The legacy Integration candidate QA workflow remains enabled, including its full
Python regression, synthetic retrieval/model smoke tests, container restart checks
and browser acceptance. The two retired entry points `/dashboard` and `/assistant`
are tested as real redirects into the unified briefing, including failed/successful
authentication, mobile layout and disconnect cleanup. The retained retail/employee
journey checks the current six-link navigation and briefing landing rather than
the removed selector/catalog landing. The new React entry remains covered by the
separate Multi-agent foundation workspace job. This preserves the unified product
instead of reviving retired screens just to satisfy old tests.

The workflow now runs on shared-branch pushes as well as PRs,
pins Ubuntu 24.04, and uses Node 24 / Playwright 1.62.1. The latter browser version
already passed the newer Multi-agent foundation workflow at
`aaa0481aaa3f090a302b97f03905a442e3c690dd`. The old 1.51.1 install failed on the
moving Ubuntu runner before any browser test could execute.

For local browser acceptance with an installed Chrome, set `RETAILOPS_BROWSER=chrome`
and `RETAILOPS_PYTHON` to the project's Python executable. CI leaves the browser
override unset and uses Playwright's installed Chromium. All three browser scripts
start disposable synthetic fixture servers, not the active retail dataset.

Regression coverage for the guard is in `tests/platform/test_branch_scope.py`.
