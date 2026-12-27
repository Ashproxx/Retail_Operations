# Password and session controls

The password/MFA provider is opt-in. Existing bearer/email launchers remain available. It uses a separate explicitly migrated credential database, and never provisions an account or converts an existing HR record at startup.

## Local operator setup

Install `requirements-dev.txt`. Choose a new local credential database. Set `RETAILOPS_DATABASE_URL` to its `sqlite+pysqlite:///...` URL for `python -m app.db upgrade`, then restore the application's original data URL. Do not migrate the assessment ledger or existing unversioned stores.

Set `RETAILOPS_AUTH_DATABASE_URL` to the migrated credential database and `RETAILOPS_AUTH_KEY` to a privately stored random 32-byte key encoded as 64 hexadecimal characters. Back up the key separately from the database; replacing it does not recover encrypted accounts. Do not put either real credentials or keys in shell arguments, Git or screenshots.

Provision through the trusted local operator command:

```powershell
.venv/Scripts/python.exe -m app.auth manager@example.test --role STORE_MANAGER --store S1
```

The command prompts for the new password twice without echoing it. Choose the actual principal and least-privilege role; the example address is a fixture. There is no public signup endpoint or seeded administrator. First sign-in requires verified authenticator enrollment, then displays ten recovery codes exactly once. Save them privately before opening the workspace. Recovery codes replace the second factor, not the password.

Enable `RETAILOPS_PASSWORD_LOGIN=true`, disable `RETAILOPS_EMAIL_LOGIN`, and set the exact `RETAILOPS_AUTH_ORIGIN`. HTTPS is required by default. The explicit `RETAILOPS_AUTH_ALLOW_LOCAL_HTTP=true` exception works only with a loopback HTTP origin; it omits Secure only for that development exception. Do not use it for a network-facing deployment. Run the normal API with the application's existing dataset configuration. No real account or active website provider was changed in this checkpoint.

## Enforced behavior

- Argon2id password + TOTP/recovery verification precedes session issuance. Account role and store scope are read from the database on every authenticated API request; JWT claims cannot grant roles. Password mode ignores bearer grants.
- Access JWTs expire after 15 minutes and contain opaque account/session IDs, no email or salary. The refresh cookie is opaque and stored only as a keyed digest. Access and refresh cookies are HttpOnly; all three cookies use SameSite=Strict and production Secure. The CSRF cookie is intentionally readable by the same-origin browser code.
- Refresh tokens rotate once. Reusing a consumed token with valid CSRF revokes its whole session family. Parallel refresh calls from one page share one request. Cross-tab refresh races fail closed and can require signing in again; this is not claimed as a distributed single-flight solution.
- Sessions expire after 30 minutes without authenticated requests or eight hours total. Background polling counts as request activity; this is not a measurement of human keyboard inactivity. Refresh never extends the absolute deadline. At most ten non-revoked families are retained per account. Logout and account disable invalidate access immediately. Account access in the workspace lists start/last-seen/expiry metadata and permits revoking only the caller's own sessions. It is a session list, not browser fingerprinting or a verified device identity.
- Unsafe requests must have the exact configured Origin. Authentication POSTs also require a same-origin custom header, JSON, an explicit length and a body no larger than 8 KiB. Password/MFA failure lockout persists in SQL independently of the request limits below. No cross-origin CORS permission is enabled.
- Mutating authenticated APIs and logout/refresh require the stored session's CSRF value. Responses use no-store, CSP, no-referrer, nosniff and frame denial; HTTPS responses add HSTS. The existing shell loads the CSRF/refresh wrapper before its API clients.
- Login/refresh/revocation events join the hash-linked, append-only credential audit transaction. Core application actions retain their existing audit path; this does not claim all legacy audit storage is migrated.

## Shared password limits

All POSTs under `/api/password/` that pass header and length checks share a rolling 60-second window. Each process admits up to 30 requests per client address and 120 in total by default. Excess requests receive HTTP 429 with `Retry-After: 60`. The guard uses the ASGI client address and ignores forwarding headers. Disable proxy header processing on the server unless you have separately configured trusted proxies.

For multiple workers, set `RETAILOPS_AUTH_RATE_LIMIT_URL` to the same dedicated database on every worker and use the same credential key. Leave it unset for the single-process demo.

- On one host use a private local file, for example `sqlite+pysqlite:///./.retailops/password-limits.db`. Ensure all workers resolve the same path. Avoid network filesystems.
- Across hosts provision an empty PostgreSQL database and use a private `postgresql+psycopg://` URL. Grant the service access to create and maintain its table. Keep application and credential stores separate.

Startup creates the limiter table. Each accepted request stores a time and a keyed address digest. The next check removes expired rows. The table holds at most 120 active entries. An unavailable store prevents startup or returns HTTP 503 during requests. Restore access to the same store before retrying. Workers never switch to local quotas on a store error.

## Issuing invitations and resets

Use a private interactive terminal on the trusted local host with the same credential database and key as the website. The CLI runs with local operator authority. Restrict access to that host and key. No public route can issue a handoff. The addresses below are synthetic.

```powershell
.venv/Scripts/python.exe -m app.auth viewer@example.test --action invite --role Viewer --store S1
.venv/Scripts/python.exe -m app.auth --action reinvite
.venv/Scripts/python.exe -m app.auth viewer@example.test --action reset
```

- For a new user, verify the intended role and scope first. Give the invitation code privately to the verified recipient. At **Accept an invitation**, they set their password, sign in and enroll an authenticator. Reissuing a pending invitation invalidates the earlier code.
- For a forgotten password on an active account, use **Forgot your password?** with a reset code, a new password and an unused authenticator or recovery code. Success closes all sessions. Sign in again using another code. A password reset keeps the enrolled authenticator.
- Codes issued by the operator expire in 15 minutes. Each works once. Deliver them through a previously verified private channel. Keep them out of URLs, logs, tickets, screenshots and shared terminals. Starting another sign-in can supersede a pending reset.
- To replace backup codes, open **Account security → Replace recovery codes**. Provide the current password and a fresh authenticator code. Save all ten new codes privately. Unused old codes stop working immediately.

## Lost authenticator and recovery codes

An ordinary password reset cannot replace a missing second factor. Follow this procedure for an active account whose authenticator is unavailable and cannot be replaced through normal sign-in.

1. Independently verify the owner against an existing trusted record, for example in person with a designated administrator. Get a second review for privileged accounts. A message from an unfamiliar address or possession of a session is insufficient. If verification fails, stop. Keep a separate restricted record of the review and operator, excluding passwords, keys and codes.
2. Notify the owner via a known channel about the planned change. Verify the target account carefully. This operation immediately invalidates previous access and cannot be undone by cancelling delivery.
3. In a private terminal, run `.venv/Scripts/python.exe -m app.auth --action reenroll`. Enter the account address at the prompt and confirm with `VERIFIED` only after the checks above. The operator attests to identity verification. The software cannot perform that external check. Wait for any temporary lockout to expire. Disabled accounts remain disabled.
4. Deliver the single-use invitation to the verified owner. If it expires while the account is invited, repeat verification and use `--action reinvite`. Do not edit the database or change grants. The old password, authenticator, recovery codes, pending challenges and previous sessions cannot restore access.
5. The owner uses **Accept an invitation**, chooses a new password, signs in, sets up a fresh authenticator and confirms it before entering the workspace. Save the new recovery codes and review recent security alerts and active sessions. Report unexpected activity to the operator immediately.

The application shows recent events under **Account security**. External identity checks, private delivery and out-of-band notifications remain the operator's responsibility. There is no automated email or SMS service. See [OWASP guidance on recovering MFA access](https://cheatsheetseries.owasp.org/cheatsheets/Multifactor_Authentication_Cheat_Sheet.html#resetting-mfa).

### Operator acceptance drill

Use a disposable workspace. Have the designated administrator and a second tester act as operator and account owner. Never use a live account for a rehearsal.

1. Verify that the test owner has signed in, then cancel the operator prompt. The current session should remain valid.
2. Follow the identity review and re-enrollment procedure above. Confirm the original session ends and the old sign-in methods fail. Sign in using the replacement invitation, new password and newly enrolled authenticator.
3. Compare the new session's role and scope with the original ones. Check the owner's security alerts. Record the reviewer, time, application revision and outcome in a restricted operational log. Do not include setup keys, invitations or screenshots.

The automated drill in `tests/platform/test_operator_drill.py` checks application behavior using synthetic identities. It cannot attest that a human verified an owner's identity or delivered the invitation privately.

## Role verification

Admin, HR, Manager and Viewer provision as `ADMIN`, `HR_ADMIN`, `MANAGEMENT` and `ANALYST`, respectively. Existing grants remain distinct. For example, a scoped `HR_USER` keeps its scope when displayed as HR. A label never grants a client, store or permission. Review both the exact grant and assigned scope before provisioning.

For a closed, checkpointed SQLite credential database, run `.venv/Scripts/python.exe -m app.auth.role_audit path/to/auth.db`. It reports aggregate counts by grant, display label and enrollment state. Unknown grants or states fail the audit. It does not modify accounts or determine whether a person's assignment is appropriate.

### Local demo assignments

Run `python -m app.auth.role_audit .retailops/local-workspace/auth.db --workspace-key secrets/local-workspace/auth.key` with the database offline. The standard template contains Admin, HR, Manager and Viewer. For an original three-account installation, use the additional `--legacy-three-account` switch. Both templates require exact matches. A mismatch needs a review of the intended grants. The audit leaves the database unchanged.

## Operational limits

Back up the migrated database and private key separately. Restore into a new path, run `python -m app.db check` against that database and verify the credential audit with an external anchor. Never delete session or audit records to repair access.

The loopback browser tests exercise a local development provider. Verify shared limits, reverse-proxy configuration and HTTPS in the target deployment. See [CREDENTIALS.md](CREDENTIALS.md) for encryption coverage and key-loss limitations.
