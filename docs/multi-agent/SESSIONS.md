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
- Unsafe requests must have the exact configured Origin. Authentication POSTs also require a same-origin custom header, JSON, an explicit length and a body no larger than 8 KiB. Auth traffic is limited to 30 attempts per address/minute and 120 globally/minute within one process. Password/MFA failure lockout persists in SQL independently of that limiter. No cross-origin CORS permission is enabled.
- Mutating authenticated APIs and logout/refresh require the stored session's CSRF value. Responses use no-store, CSP, no-referrer, nosniff and frame denial; HTTPS responses add HSTS. The existing shell loads the CSRF/refresh wrapper before its API clients.
- Login/refresh/revocation events join the hash-linked, append-only credential audit transaction. Core application actions retain their existing audit path; this does not claim all legacy audit storage is migrated.

## Recovery and limits

Back up the migrated database consistently, plus its private key in a separate secure location. Restore into a new path, run `python -m app.db check` with that database URL, and verify the credential audit using a previously saved external anchor if rollback detection is needed. Never delete session/audit records to repair access. Lost password plus lost recovery material needs an explicit administrator recovery workflow; password reset, authenticator replacement, recovery-code rotation and invitations are not implemented yet.

This is a single-process local development provider. Distributed throttling, login anomaly detection/notifications, reverse-proxy acceptance, production HTTPS/browser acceptance and live PostgreSQL concurrency remain open. Existing salary/HR payload encryption has not been migrated; only the new credential and synthetic-candidate private fields are encrypted. There is no claim of complete Phase 2 or production readiness.

Browser acceptance on 1 December 2026 used an isolated loopback database and synthetic account: password step, TOTP sign-in, unified Home, account session list, and revocation returning to login all succeeded; no console errors were observed. The development-only HTTP exception was explicit. The temporary server was stopped afterward. Secure-cookie/CSRF/origin/expiry/replay behavior is separately exercised by HTTP/service tests. The mechanical design detector returned no findings but could not resolve routed CSS paths, so that scan is not a complete contrast/accessibility audit.


Final checkpoint verification: 475 full-suite tests passed, with three unrelated optional/live-runtime skips. Six dedicated session tests cover replay-family revocation, invalid signatures/algorithms, ownership, account scope changes/disable, idle/absolute expiry, HTTP cookies/CSRF/origin/logout, rejected extra fields/large bodies, configuration and throttling. The browser wrapper's separate Node test covers concurrent refresh, retry bodies and preventing CSRF leakage to another origin. See the status ledger for exact environments and logs.
