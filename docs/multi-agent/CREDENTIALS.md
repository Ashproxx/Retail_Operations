# Password and MFA credential foundation

The Phase 2 credential service backs the opt-in website provider. See [SESSIONS.md](SESSIONS.md) for setup, invitations, password resets, mandatory re-enrollment, local security alerts and a read-only grant audit. Existing launchers and grants remain available.

## Implemented state machine

`app.auth.credentials.Credentials` requires a `Database` in explicitly migrated mode and a private 32-byte key supplied by trusted server configuration. There is no default key, generated fallback, key file, environment logging or public signup route.

1. A server-authenticated `ADMIN` context provisions an account with its authoritative principal, existing `Role` and store grants. It starts `pending`; password knowledge alone cannot produce a verified identity. A client-supplied role/context must never be passed through as authority.
2. `begin(email, password)` verifies Argon2id and returns a five-minute, purpose-bound opaque challenge. A new challenge supersedes that account's previous challenge and pending setup. Unknown accounts use a dummy Argon2 verification and the same authentication-failure message; no constant-time HTTP guarantee is claimed.
3. `setup_totp(challenge)` returns a secret provisioning URI only for pending enrollment. Repeated setup with the same valid challenge returns the same pending secret. It does not activate MFA.
4. `confirm_totp(challenge, code)` verifies an authenticator code, atomically activates the account, consumes the challenge and returns ten random recovery codes once. The setup code's time step is recorded so it cannot be used again to log in.
5. For an active account, `begin` returns a login challenge. `verify(challenge, code)` requires either an unused TOTP time step or an explicitly selected unused recovery code. Success consumes the challenge and returns the current server-owned identity/grants. This internal return value is **not a session token or a browser credential**.
6. `disable(admin, account_id)` increments the credential version and invalidates pending challenges. The same transaction revokes the account's existing session families.

Passwords contain 15–128 characters, allow spaces, and are neither trimmed nor silently truncated. Argon2id uses 64 MiB memory, three iterations and one lane, with per-password salts. Compatible older hashes are upgraded only after successful verification. Cost/resource tuning needs measured deployment-specific load tests before exposure.

TOTP uses six digits, 30-second steps and at most one step of clock tolerance each way. A matched step must be strictly newer than the last consumed step. A challenge cannot serve as another account/purpose or survive expiry, activation/version change or disablement. Recovery codes contain 144 bits of randomness and are stored only as purpose/account-bound HMACs. They require a valid password challenge, are not reusable, and do not reset the TOTP secret by themselves. A signed-in user can rotate all codes with the current password and a fresh TOTP. Resetting a forgotten password requires an operator handoff and an existing second factor. After independent identity verification, an operator can invalidate all old credentials and require fresh enrollment via invitation.

Password and MFA failures share one persistent account counter. Five failures lock the account for 15 minutes and invalidate pending challenges. Repeating a successful password step does not reset that counter. Full MFA success or expiry of the lock allows recovery. The HTTP layer separately limits requests per address and per process.

## Encryption, audit and transactions

The private root key derives separate AES-256-GCM and HMAC keys through HKDF. Encrypted email, principal and pending/active TOTP values use a fresh 96-bit nonce and associated data binding the version, account ID and field name. Ciphertext from another account/field or another key cannot be substituted. The database stores a keyed binding on first initialization and refuses reopening with a different root key; it does not silently create duplicate identities under a changed lookup key.

Scope grants and account IDs remain metadata. ASCII email addresses are normalized by trimming/lowercasing. International addresses remain unsupported. Employee data has a separate storage and access policy below.

All credential changes, failure counters, challenge/code consumption and audit events share one transaction. SQLite uses `BEGIN IMMEDIATE`; PostgreSQL uses a locked singleton audit-state row. This serializes credential writes across service instances. It favors predictable correctness for the local foundation and is not a scalable authentication-throughput claim. Failure to append audit rolls back successful credential changes/consumption.

`auth_events` stores account IDs, keyed actor digests, action/outcome, UTC epoch timestamp and a hash-linked sequence. It stores no password, email, OTP, provisioning URI, recovery code, authorization header or raw query. Database triggers reject UPDATE/DELETE; PostgreSQL also rejects TRUNCATE. `verify_audit()` checks the retained chain/state, and an independently retained `{sequence, head}` anchor can detect rollback. A database owner can remove triggers or rewrite a complete chain; local append restrictions are not immutable external storage. Keep trusted anchors outside the database when using it operationally. Audit retention/archival is still to be designed.

## HR privacy and storage

| Data source | Stored fields and access |
| --- | --- |
| Synthetic candidate | The generator seals `display_name`, `email` and `salary_cents_month` together in `world_records.data.private_cipher`. AES-256-GCM authenticates the version, employee ID and `world-pii` purpose. Employee IDs, manager links, skills, capacity, onboarding, assignments, attendance and leave remain readable in the database. |
| Retained employee import | `employees.payload` holds plaintext JSON including names, birth dates, salaries, incentives and benefits. `employees.search_name` indexes normalized names in plaintext. `store_staffing.payload` contains plaintext payroll aggregates. Application role checks do not encrypt the database, original workbooks or backups. |

The [candidate specialist](OPERATIONS_SPECIALISTS.md) decrypts only for `HR_ADMIN` with a client grant and an employee assigned within the requested scope. Even `ADMIN` and `HR_USER` cannot use private mode. The retained employee service separately permits full profiles to global `HR_ADMIN` and store-scoped `HR_USER`. Store managers can see operational details including names and attendance. Keep the legacy importer restricted to synthetic fixtures.

Use an independent 32-byte random world key. The local launcher stores it in `world.key`. For manual setup, supply the matching 64 hex characters as `RETAILOPS_WORLD_KEY` to seed or validate and `RETAILOPS_CANDIDATE_PRIVATE_KEY` to the reader. Keep keys out of Git, logs and command arguments. Back up keys separately under restricted access. A missing or incorrect reader key prevents private reads. Restore the matching key and verified snapshot together. No automatic rotation exists. The fictional values follow a reproducible generator, so this test cannot demonstrate secrecy of real employee data.

### Before migrating retained employee data

No migration runs during account setup or candidate generation. A future migration must cover the importer, profile and aggregate readers, normalized search index, exports and backups.

1. Pause imports and writes. Take a consistent protected snapshot, record the application and schema versions and rehearse restoration in isolation.
2. Build a separate encrypted copy with its own managed, versioned key and authenticated record bindings. Replace plaintext search indexes. Reconcile counts, links, authorized field values and payroll totals. Check for residual plaintext and verify denied reads, key loss handling and audit redaction before switching.
3. Keep writes paused through cutover checks. On failure, restore the previous application and snapshot together under the original restrictions. If writes resumed, reconcile changes before rollback. Restrict and retire plaintext copies, journals and old backups under the retention policy.

Run `python -m pytest tests/platform/test_operations_specialists.py -k "private_fields_at_rest or only_hr_admin or private_fields_require" -q` for the disposable SQLite check. It compares all 48 stored employees against generated values, verifies employee and purpose binding, checks the file hash and observes which requests trigger decryption. It never opens a configured employee database.

## Migration and recovery

Revision `20261201_0002` adds five auth tables to the frozen 15-table core baseline. It creates only an empty audit-state marker; it seeds no users, passwords, approvals or operational data. The first credential-service initialization binds the private key and appends a key-binding event. The original `20261201_0001` revision is unchanged.

Use the [foundation procedure](FOUNDATION.md) on a new isolated database, or back up an already managed platform database before explicit upgrade. Do not point Alembic at the active seasonal/planning database. The credential service refuses legacy mode. Schema downgrade is disabled to avoid losing credentials, consumed-code history or audit evidence.

Back up database, private root key and independent audit anchor as separate protected assets. Restore into a different database first, use the matching application schema version and original key, and verify the chain. Key loss makes encrypted credentials unrecoverable; do not replace the key and claim existing accounts were recovered. Key rotation needs an explicit, transactional re-encryption/re-indexing design and is not implemented. Tests use generated or fixed fixture keys only.

## Verification

The platform tests cover real Argon2id, AES-GCM and TOTP operations, role mapping, challenge expiry and replay, lockout, encrypted-field substitution, rollback, concurrent single use, recovery, session revocation and audit integrity. Live PostgreSQL tests require a designated disposable localhost database ending in `_test`. Browser tests in `scripts/check_workspace_sessions.cjs` exercise the built application with temporary synthetic accounts. These checks do not certify a production deployment.

References: [Argon2-cffi hashing guidance](https://argon2-cffi.readthedocs.io/en/stable/howto.html), [PyOTP replay/security guidance](https://pyauth.github.io/pyotp/), [Cryptography authenticated encryption](https://cryptography.io/en/latest/hazmat/primitives/aead/), and [OWASP MFA guidance](https://cheatsheetseries.owasp.org/cheatsheets/Multifactor_Authentication_Cheat_Sheet.html).
