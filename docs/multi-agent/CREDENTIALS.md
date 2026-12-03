# Password and MFA credential foundation

This document describes the persisted Phase 2 credential component. The subsequent opt-in website provider now adds JWT/refresh sessions, CSRF/origin/rate guards, local operator provisioning and the password/authenticator UI; see [SESSIONS.md](SESSIONS.md) for current setup and verification. Existing email/terminal-token launchers, grants, HR roles and active assessment data remain unchanged until explicitly configured. Recovery/reset, invitations, anomaly alerts and migration of existing HR private fields remain open.

## Implemented state machine

`app.auth.credentials.Credentials` requires a `Database` in explicitly migrated mode and a private 32-byte key supplied by trusted server configuration. There is no default key, generated fallback, key file, environment logging or public signup route.

1. A server-authenticated `ADMIN` context provisions an account with its authoritative principal, existing `Role` and store grants. It starts `pending`; password knowledge alone cannot produce a verified identity. A client-supplied role/context must never be passed through as authority.
2. `begin(email, password)` verifies Argon2id and returns a five-minute, purpose-bound opaque challenge. A new challenge supersedes that account's previous challenge and pending setup. Unknown accounts use a dummy Argon2 verification and the same authentication-failure message; no constant-time HTTP guarantee is claimed.
3. `setup_totp(challenge)` returns a secret provisioning URI only for pending enrollment. Repeated setup with the same valid challenge returns the same pending secret. It does not activate MFA.
4. `confirm_totp(challenge, code)` verifies an authenticator code, atomically activates the account, consumes the challenge and returns ten random recovery codes once. The setup code's time step is recorded so it cannot be used again to log in.
5. For an active account, `begin` returns a login challenge. `verify(challenge, code)` requires either an unused TOTP time step or an explicitly selected unused recovery code. Success consumes the challenge and returns the current server-owned identity/grants. This internal return value is **not a session token or a browser credential**.
6. `disable(admin, account_id)` increments the credential version and invalidates pending challenges. Session-family revocation must be implemented when sessions are added; none are issued by this component.

Passwords contain 15–128 characters, allow spaces, and are neither trimmed nor silently truncated. Argon2id uses 64 MiB memory, three iterations and one lane, with per-password salts. Compatible older hashes are upgraded only after successful verification. Cost/resource tuning needs measured deployment-specific load tests before exposure.

TOTP uses six digits, 30-second steps and at most one step of clock tolerance each way. A matched step must be strictly newer than the last consumed step. A challenge cannot serve as another account/purpose or survive expiry, activation/version change or disablement. Recovery codes contain 144 bits of randomness and are stored only as purpose/account-bound HMACs. They require a valid password challenge, are not reusable, and do not reset the TOTP secret by themselves. Recovery-code replacement and lost-authenticator/password recovery procedures are not implemented yet.

Password and MFA failures share one persistent account counter. Five failures lock the account for 15 minutes and invalidate pending challenges. Repeating a successful password step does not reset that counter. Full MFA success or expiry of the lock allows recovery. This per-account control is not IP/global request throttling or protection from resource exhaustion; those remain mandatory before HTTP integration.

## Encryption, audit and transactions

The private root key derives separate AES-256-GCM and HMAC keys through HKDF. Encrypted email, principal and pending/active TOTP values use a fresh 96-bit nonce and associated data binding the version, account ID and field name. Ciphertext from another account/field or another key cannot be substituted. The database stores a keyed binding on first initialization and refuses reopening with a different root key; it does not silently create duplicate identities under a changed lookup key.

Existing HR salary/PII payloads are **not migrated or encrypted by this change**. The encryption primitive can support that later migration, but its actual coverage is limited to the new credential fields. Scope grants and account IDs remain metadata. ASCII email addresses are normalized by trimming/lowercasing; international-address handling remains unsupported.

All credential changes, failure counters, challenge/code consumption and audit events share one transaction. SQLite uses `BEGIN IMMEDIATE`; PostgreSQL uses a locked singleton audit-state row. This serializes credential writes across service instances. It favors predictable correctness for the local foundation and is not a scalable authentication-throughput claim. Failure to append audit rolls back successful credential changes/consumption.

`auth_events` stores account IDs, keyed actor digests, action/outcome, UTC epoch timestamp and a hash-linked sequence. It stores no password, email, OTP, provisioning URI, recovery code, authorization header or raw query. Database triggers reject UPDATE/DELETE; PostgreSQL also rejects TRUNCATE. `verify_audit()` checks the retained chain/state, and an independently retained `{sequence, head}` anchor can detect rollback. A database owner can remove triggers or rewrite a complete chain; local append restrictions are not immutable external storage. Keep trusted anchors outside the database when using it operationally. Audit retention/archival is still to be designed.

## Migration and recovery

Revision `20261201_0002` adds five auth tables to the frozen 15-table core baseline. It creates only an empty audit-state marker; it seeds no users, passwords, approvals or operational data. The first credential-service initialization binds the private key and appends a key-binding event. The original `20261201_0001` revision is unchanged.

Use the [foundation procedure](FOUNDATION.md) on a new isolated database, or back up an already managed platform database before explicit upgrade. Do not point Alembic at the active seasonal/planning database. The credential service refuses legacy mode. Schema downgrade is disabled to avoid losing credentials, consumed-code history or audit evidence.

Back up database, private root key and independent audit anchor as separate protected assets. Restore into a different database first, use the matching application schema version and original key, and verify the chain. Key loss makes encrypted credentials unrecoverable; do not replace the key and claim existing accounts were recovered. Key rotation needs an explicit, transactional re-encryption/re-indexing design and is not implemented. Tests use generated/fixed fixture keys only; no real account has been provisioned.

## Verification and remaining work

Tests in `tests/platform/test_credentials.py` exercise actual Argon2id/AES-GCM/TOTP implementations, state persistence, password/MFA separation, replay/expiry, shared lockout, single-use account-bound recovery, concurrent consumption, administrative denial/disable, rollback after audit failure, audit triggers/anchors, key mismatch, encrypted-field substitution and upgrade preservation. Optional PostgreSQL acceptance additionally covers row-lock concurrency, lockout and trigger behavior. Those PostgreSQL tests run only against a declared disposable localhost database ending `_test`; they remain skipped on this host.

Verified 1 December 2026: 53 focused tests passed on both Python 3.11 and 3.12, with two live-PostgreSQL skips in each. Full existing-environment regression: 465 passed, three skipped (the same two checks plus the optional planning soak). Ruff and dependency checks pass. These results establish the tested service transitions, not finished HTTP authentication, rendered login acceptance, independent security certification or PostgreSQL execution.

The session follow-up implements bootstrap, JWT/refresh families, revocation/idle controls, CSRF/origin/security headers, bounded auth requests and role/scope/version reauthorization. Before replacing an existing login, finish safe password reset/authenticator recovery, invitations and broader keyboard/mobile/recovery acceptance. No real credentials should appear in chat, command arguments, logs or screenshots. The 465-test figure above is the earlier credential-only checkpoint, not the latest session/dataset regression.

References: [Argon2-cffi hashing guidance](https://argon2-cffi.readthedocs.io/en/stable/howto.html), [PyOTP replay/security guidance](https://pyauth.github.io/pyotp/), [Cryptography authenticated encryption](https://cryptography.io/en/latest/hazmat/primitives/aead/), and [OWASP MFA guidance](https://cheatsheetseries.owasp.org/cheatsheets/Multifactor_Authentication_Cheat_Sheet.html).
