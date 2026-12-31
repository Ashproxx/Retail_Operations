# Phase 7 · Store operations and email

## Choose the data source

The [existing local launcher](LOCAL_WORKSPACE.md) still starts the synthetic Phase 6 workspace. Its assistant and client inbox display the synthetic source date. The assistant can draft messages. It has no delivery tool.

For real data, use a separate local process and **new** SQLite database. Never point another launcher at the real ledger. Keep CSVs, grants, audit files and the database outside Git in a private directory. Use the project Python environment with the development dependencies. Build the same workspace UI with `npm ci` and `npm run build:workspace`.

## Provision a ledger

Prepare three UTF-8 CSVs. Header names are exact. Each file accepts up to 10,000 rows and 20 MB. Use identifiers of up to 128 ASCII letters, digits, dots, hyphens or underscores, starting with a letter or digit.

| File | Headers | Rules |
| --- | --- | --- |
| stores.csv | `store_id,client_id,name` | Globally unique store ID |
| products.csv | `client_id,sku_id,name` | Unique SKU within client |
| opening_stock.csv | `store_id,sku_id,quantity` | One row per known position, whole units from 0 to 1,000,000,000 |

Blank quantities and absent positions are unknown. The store and item must belong to the same client. Each client needs both stores and products. Import a current physical snapshot before entering subsequent movements. Never replay events already reflected in opening balances. The displayed data time is the UTC import or latest committed movement time for the selected positions. It does not establish the time of a physical count.

Run the following from the checkout, substituting private paths.

```sh
python -m app.real init --csv-dir /private/import --db /private/operations.sqlite
python -m app.real serve --db /private/operations.sqlite --grants /private/grants.json --weather LAT LON
```

Supply the actual workspace latitude and longitude in decimal degrees. Omitting `--weather` leaves weather unavailable. The weather tool sends only the configured coordinates and forecast parameters to Open-Meteo over HTTPS. It reports the current UTC hour's forecast, with fetch time and attribution. The connector caches forecasts for up to an hour and withholds expired fallback data.

Use a separate operator-managed JSON array of access grants. Provision a unique high-entropy opaque token per user through a private channel. Store only the lowercase SHA-256 hex digest of the token's UTF-8 bytes in the grants file. Each object has `token_sha256`, `principal_id`, `role`, `client_ids`, `store_ids` and optional timezone-aware `expires_at`. Use one principal per grant. Restart after changing grants. Open [Store operations](http://127.0.0.1:8017/models) and enter the token. It stays in tab memory. This loopback profile uses bearer grants, separate from demo passwords and MFA.

Store managers need both client and store grants. Administrators have global access. Only these two roles can record movements. Inventory managers can read stock. Analysts and pricing analysts can read sales. Other roles have no real ledger tools. The app exposes no demo records, email drafts, HR, project or client support integrations in this profile.

## Enter and verify movements

POS timestamps must be at or after the opening import. The signed route treats times without an offset as India time. The unified page reads both stock and sales in one database transaction where both grants apply. Legacy SQLite services refuse the real ledger.

1. Select a client, store and product. Ask “How many units sold?” and “How much stock is on hand?”.
2. Record a sale with a unique transaction ID. The selected units sold increase and known stock decreases together. A return increases returned units and stock. A restock only increases stock.
3. Repeat the identical transaction. The response says duplicate and balances stay unchanged. Reusing an ID for different input fails. Use the original ID after an interrupted request. Never enter the same movement once manually and again under another ID.
4. The page refreshes after entry and polls every 15 seconds while visible. Each question reads a new SQL snapshot, without caching answers. Missing starting balances stay unknown. Sales are gross recorded units since import with returns shown separately. Revenue and historical window calculations are unavailable. The real supervisor uses deterministic tools and explicit selectors. It does not send records to a model.

The legacy real-time and ML launchers stored POS events without applying them to Phase 6 inventory. Use the **real process** for this integration. It mounts the existing signed `POST /api/stream/ingest` route and writes the same `sales_events` schema plus one movement and stock update inside a single SQLite transaction. The browser uses `POST /api/stock/entries` with the authenticated user. It never receives the webhook secret.

Configure `RETAILOPS_STREAM_HMAC_KEY` privately on the server and POS sender only, with at least 32 random characters. Sign the timestamp, a dot and the exact raw JSON bytes with HMAC-SHA256. Send the hex digest in `X-Event-Signature`, Unix seconds in `X-Event-Timestamp`, and the authorized bearer grant. The body uses the existing Sales_Transactions payload with `synthetic` set to false. Keep POS transaction IDs unique across stores and retries. The dedicated real profile does not enable simulator feeds or legacy observation imports.

## Review and release a draft

Drafts created with a recipient have client-facing text ready for review. When adding a recipient to an internal draft, remove the draft marker and internal notes before approval. The outbox blocks Gmail release if the draft marker remains.

Open **Draft inbox** in the synthetic workspace. Specify a single recipient, save the draft and have another authorized reviewer check the exact subject, text, recipient, synthetic date and evidence. Approval alone does not send. The author can revise an unsent approved draft and return it to pending. Revision history preserves the reviewer, time and prior wording.

Keep these settings in the local ignored `.env` file. No credentials are needed for the local outbox.

```dotenv
SEND_EMAIL=false
ALLOWED_RECIPIENTS=
```

For an explicitly enabled deployment, store a Gmail app password under `GMAIL_APP_PASSWORD` in that file, set a comma-separated exact address list and enable `SEND_EMAIL=true`. Environment settings override the file for the switch and allowlist only. Refresh the workspace. The approving reviewer must explicitly choose Gmail release and confirm. The server checks the current version and recipient again. It uses `projectmini2005@gmail.com` through `smtp.gmail.com` port 587 with STARTTLS. The subject always includes the synthetic source and date.

A local outbox entry never auto-sends. A reserved or uncertain delivery is locked. Check the sender's Sent folder and revision history before taking any further action. A successful SMTP handoff cannot guarantee final delivery. Keep sending disabled for tests.

## Regression checks

Run `python -m pytest tests/platform/test_real_workspace.py tests/platform/test_client_relations.py` and the existing workspace checks. Tests use disposable records, a mocked Open-Meteo transport and an SMTP test double. No customer imports or Gmail credentials are required.
