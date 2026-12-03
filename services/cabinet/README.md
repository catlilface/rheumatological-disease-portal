# Cabinet owner

Fresh installs start empty. The `cabinet` executable in the BFF image owns `mis_cabinet` (app role `mis_cabinet_app`); BFF and Reporting have no credentials for it. No import, Valkey, external scheduler, email or push provider is required. The screening service owns result history; Cabinet does not copy or modify it.

## Commands and retries

BFF validates the existing OpenAPI command, browser cookie, form session and current IAM resource access. It publishes to `dev.cabinet.commands.v1` with all ISR acknowledgements. Version 1 is an AES-256-GCM sealed JSON record (`Command` in `services/bff/internal/repo/cabinet/transport.go`), with a random nonce. AAD binds the protocol, topic and opaque per-owner partition key. Only the producer and owner mount `cabinet-command-key`. The encrypted record contains subject/session IDs, action, target, request body, issue time, command and operation UUIDs, idempotency key and request fingerprint. It contains **no** access/refresh token. Do not reuse the Content command key.

The owner authenticates the envelope before touching IAM or PostgreSQL. A separate cabinet-only mTLS IAM method checks the *current* session, patient role, medical consent, owner, action and issue window. Revocation produces a rejected operation, not a medical-data change. Transient errors leave the offset uncommitted; Compose/Kubernetes restarts the consumer. A per-subject transaction lock serializes changes. The aggregate, terminal operation and `(subject, intent)` fingerprint commit together; the offset is acknowledged afterward. Replays cannot apply the mutation twice. Different payload with the same cabinet intent is a conflict.

BFF returns `202` with the **owner's** operation ID, not a locally invented success. It waits for the receipt via gRPC within the request deadline. On timeout it may return `503` after Kafka accepted a record; retry the identical request with the **same key**. Consult `status_url` for the outcome. There is no local fallback on a production dependency failure.

## Queries and reminders

Private `rheuma.cabinet.v1.CabinetQueries/Read` runs on `cabinet:50051` with mutual TLS. Requests carry the current access token in `authorization: Bearer …` metadata and the expected session in `session_id`. The owner authenticates, checks IAM, and scopes every lookup to the authenticated subject. Browser routes are unchanged. Read and write requests from a stale browser session are refused.

Calendar slots are projected from immutable schedule revisions, inclusive course dates, local wall times and IANA zone. An edit, timezone change or stop only changes the future; marks and read receipts are durable. A nonexistent spring-forward time is skipped; a repeating fall-back time has one slot. Dose queries accept up to one year between date boundaries. A due in-app reminder is visible on read only if the channel was enabled for that slot; initially entering a course can show overdue slots from **today**, not reminders for past days. Marking before the due instant suppresses that reminder. The patient UI refreshes visible due lists every minute. Nothing is sent outside the portal, and selecting `email`/`push` does not fabricate an in-app or delivery record.

Reporting can use its dedicated client certificate (`/run/cabinet-tls`) and a live patient token to call `Read` with `action=doctorSnapshot`, `session_id`, both date bounds and an explicit subset of `sections` (`diary`, `medications`, `intakes`). The JSON result has only the requested sections, from one owner-scoped aggregate read. Medication revisions carry their effective bounds and timezone. Large reports fail rather than silently truncating (one-year period, 10,000 rows per section, gRPC message-size limit). Cabinet supplies source data only; it does not generate, approve or claim delivery of a PDF.

## Verification

- `cd services/bff && go test -race ./...`
- `cd frontend && npm ci && npm test && npm run build`
- From the root: `bash services/cabinet/test-stack.sh` (Docker Compose with `!override`, Python 3 and OpenSSL 3). Set `CABINET_TEST_BROWSER=1` to also run Chrome/Playwright after installing frontend dependencies. The script uses an isolated random project, fresh synthetic credentials, private networks, ephemeral loopback ports and temporary image tags/volumes. It does not use a real `.env` or existing database. It checks live IAM, Kafka, PostgreSQL, mTLS report reads, consent withdrawal, isolation, replay and restart.

The store deliberately keeps one JSONB aggregate per patient. Writes serialize within a patient, and long histories cost more to project. This is a simple initial owner, not a load-tested mass notification service.

## Optional SNILS integration requisite

The patient can add, edit or clear SNILS in the cabinet before or after onboarding.
It is optional and is used only as an integration requisite, never for sign-in,
medical decisions or as the patient's primary identifier. It is not included in
`doctorSnapshot` report sections. Validation checks the requested 11-digit format,
not the official checksum. Leading zeros are preserved.

`GET /api/v1/me/onboarding` returns `snils` as `null` or `XXX-XXX-XXX XX`.
`PUT /api/v1/me/snils` accepts `{ "snils": "123-456-789 01" }`, eleven ASCII digits
without separators, or `null`/an empty string to clear the value. The `snils`
property is required in the command body. The command uses the existing browser
session guard, encrypted Kafka transport, current IAM consent/ownership checks,
receipt, operation status and idempotency rules.

Nonempty values are unique across patients. Migration `003_snils.sql` adds the
nullable stored generated `cabinet_records.snils` column from the JSON aggregate,
a format check and the `cabinet_records_snils_unique` UNIQUE constraint. Multiple
NULL values are allowed. The legacy BFF archive has an equivalent migration.
Apply migrations before starting the updated services (`make up` does this).
Old snapshots without SNILS remain readable as `null`.

The snapshot write functions catch expected uniqueness conflicts inside PostgreSQL,
so normal duplicate submissions do not emit the identifier in server error logs.
A duplicate produces a terminal rejected operation with code `SNILS_ALREADY_EXISTS`;
the consumer commits that outcome and continues. The conflicting snapshot is not
saved, and the number is not included in errors or logs. Clearing a value releases
it for another patient. Integration tests exercise normalized duplicates,
concurrent claims, clear/reuse, stale sessions, consent withdrawal and restart.
