# CHERRY AI Part 4.3 — Device Ecosystem & Integration Engine

## Scope and compatibility

Part 4.3 extends the existing identity, pairing, device registry, signed-receipt, connector, Android, and Windows executor foundations. It must not create a second identity system, a second task lifecycle, or a parallel execution authority. Existing CHERRY AI branding, Android application ID, approval gates, capability grants, and receipt verification remain unchanged.

## Implemented slice: account-scoped metadata synchronization

- Android WorkManager now pulls bounded metadata pages with its existing Keystore-protected device token, validates event schemas/cursors, persists the local projection before acknowledgement, and stops background execution if the device is no longer linked.
- Windows desktop executor now periodically pulls the same feed using its existing Windows Credential Manager token, validates the event envelope, atomically persists a device-scoped metadata projection, and acknowledges only after local persistence.
- Both clients can recover a stale cursor after account re-link by rebuilding the metadata projection from the retained feed. Neither client replays task commands or treats metadata as execution authority.

## Server synchronization contract

- Add an append-only, account-scoped change feed with opaque monotonically increasing cursors.
- Publish only allow-listed metadata events for encrypted-profile revision changes and linked-device link/unlink changes, in the same SQLite transaction as each identity mutation.
- Use account-scoped idempotency keys; reusing a key for different content is rejected.
- Android and Windows background clients pull bounded pages and acknowledge progress with their device credential; the backend resolves that credential to its currently linked account, so no separate interactive account session is required.
- Pull responses include the device's previous acknowledgement checkpoint so clients that rebuild lost local state can replay through that point before sending a new monotonic acknowledgement.
- Acknowledgements are monotonic and cannot move beyond the account's latest event cursor.
- Event payload schemas are closed and small. No passwords, bearer tokens, connector credentials, profile ciphertext, screenshots, task arguments, transcripts, or execution receipts are synchronized.
- Device unlink events are retained as tombstones in the feed so a client that reconnects later can converge its linked-device list.

## Explicit boundaries

This feed is a metadata synchronization primitive, not an offline action queue. It does not replay commands, approve actions, or authorize execution. Existing task claims, device capability grants, approval records, signed receipts, and server-side verification remain authoritative.

The current Part 4.2 durable queue is at-least-once and remains distinct from this client change feed. Multi-replica mission execution is not claimed while the MissionStore and quota transaction path remain SQLite-backed.

## Follow-on implementation gates

1. Extend the Android and Windows pull/ack clients with replay-safe local metadata projections and durable checkpoints.
2. Add replay-safe task status/event projections without accepting client-authored execution outcomes.
3. Add deletion propagation for account-owned syncable records with explicit tombstone retention and restore semantics.
4. Add reconnect, duplicate delivery, stale cursor, account switching, revoked device, and offline/online transition tests.
5. Validate actual Android and Windows clients on physical devices; hosted CI is not a substitute.

## Acceptance criteria

- Cross-account reads and acknowledgements are impossible.
- A revoked or unlinked device cannot acknowledge new changes.
- Duplicate publication is idempotent; conflicting idempotency-key reuse fails.
- Cursors are strictly monotonic per device and cannot exceed the account feed head.
- Page sizes and payloads are bounded.
- Event schemas reject arbitrary keys and secret-bearing payloads.
- Existing profile revision conflicts and account identity behavior remain unchanged.
