# Phase 9 — Cryptographically Verified Device Execution Receipts

## Purpose

A successful device result is accepted only when the authenticated paired device signs a short-lived receipt with its own ECDSA P-256 key. The backend stores the public key only. The private key never leaves the device.

## Pairing and key storage

- Windows generates a P-256 key pair during pairing. Its private key is stored in Windows Credential Manager through the Windows keyring backend.
- Android generates a P-256 key pair in Android Keystore. The private key is non-exportable; only the SubjectPublicKeyInfo public key is sent during pairing.
- The backend validates the curve and PEM encoding, then stores the public key in the paired-device registry.
- Existing SQLite registries are migrated by adding the nullable `public_key_pem` column.
- A device paired before this feature must be disconnected and paired again with an updated client before it can submit any successful result, whether or not the outcome is independently verified. Failed results remain reportable to support recovery.

## Receipt contract

The signed payload contains:

- protocol version and globally unique receipt ID;
- server-derived account ID and the authenticated device ID;
- task ID, step ID, capability, and SHA-256 hash of canonical JSON arguments;
- success and verification flags;
- issue and expiry timestamps (client receipts are valid for 120 seconds);
- bounded evidence describing the local result.

The payload is canonical JSON (sorted object keys, compact separators, UTF-8, no NaN values) and signed with ECDSA P-256 / SHA-256. The signature is Base64-encoded DER.

## Backend enforcement

The authenticated result endpoint requires a device signature for every successful Windows/Android execution result, including results whose outcome is not independently verified. Failed results may be reported without a success receipt. Browser sessions retain their separate server-managed page-evidence trust model until browser-key support is implemented.

The authenticated result endpoint:

1. Confirms the task belongs to the authenticated device's linked account.
2. Confirms the device still owns the active claim for the exact step.
3. Derives the expected account, device, task, step, capability, and arguments hash from server-side records.
4. Validates receipt structure, payload binding, freshness, registered public key, and ECDSA signature.
5. Consumes the receipt ID in the same SQLite write transaction as result recording. The unique primary key prevents concurrent or later replay.
6. Rejects successful verified results from devices that have no registered signing key. It does not silently downgrade a missing or invalid signature.

## Key rotation and revocation

Disconnecting a device revokes its bearer credential and clears the local signing key. Pairing again generates a new device identity and a new key pair. The account owner should revoke the old device entry if it was not cleanly disconnected before re-pairing. A revoked device cannot authenticate to submit results.

## Trust boundary and limitations

A valid signature proves that the registered device key signed the reported payload and that the payload matches the server's task/step context. It does **not** independently prove that an external website, application, or third-party service completed an action. Outcome verification still depends on the executor's evidence and the separate server verification workflow. Browser page evidence must not be described as device-signed evidence unless it is actually signed by a registered browser device key.

## Validation

The automated checks cover P-256 key validation, valid signatures, tampering, account/context mismatch, expiry, missing signing keys, receipt replay, desktop receipt generation, Android compilation, and the full backend/desktop test suites. Physical Android and Windows smoke tests remain necessary before production rollout.
