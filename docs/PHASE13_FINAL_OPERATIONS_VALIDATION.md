# CHERRY AI Phase 13 — Final Operations Validation Runbook

This runbook distinguishes repeatable automated checks from live operator/device checks. Never paste production credentials into command history, CI logs, or issue comments. Run these on a staging deployment first.

## 1. Production DNS, TLS certificate, and HTTPS readiness

Prerequisites: a deployed API origin, DNS records pointing to the intended VM, ports 80/443 reachable, and Caddy allowed to obtain/renew its certificate.

From a trusted operator machine:

```bash
python backend/check_production_endpoint.py --url https://api.example.com --expected-ip 203.0.113.20
```

Omit `--expected-ip` if the deployment intentionally uses multiple addresses/CDN. The diagnostic resolves DNS, checks that the TLS hostname certificate validates and is not expired, then requires HTTP 200 from `/health/ready`. The sample domain and address above are placeholders; use the operator's real values. Save the non-secret JSON output with the release evidence. This check does not prove certificate renewal over time; monitor renewal and repeat after DNS/firewall changes.

## 2. Backup restoration drill (isolated)

CI performs a seeded, disposable-volume backup → verifier → isolated restore drill and checks integrity for the three SQLite files plus an upload marker. The restored files land in a fresh directory; the live data volume is never targeted.

For an operator drill, first create a backup and verify it:

```bash
cd backend
docker compose --profile backup run --rm backup
archive="$(find backups -maxdepth 1 -type f -name 'vosi-backup-*.tar.gz' -printf '%T@ %p\\n' | sort -nr | head -n 1 | cut -d' ' -f2-)"
test -n "$archive"
docker compose --profile backup run --rm --entrypoint python backup verify_backup_vosi.py "/backups/$(basename "$archive")"
```

Restore into a **new isolated directory**, not the live `/data` volume:

```bash
docker compose --profile backup run --rm --entrypoint python backup restore_backup_vosi.py "/backups/$(basename "$archive")" --destination /tmp/cherry-restore-drill
```

The backup container's `/tmp` is ephemeral. For a fuller operator drill, bind-mount a protected, empty staging path and point `--destination` there, then validate application-level records and uploads in staging. Do not replace production files until a separate approved maintenance plan, rollback plan, and integrity validation are completed. Record elapsed restore time and compare against the 4-hour planning RTO; verify backup age against the 24-hour planning RPO. Encrypt and retain off-host copies according to policy.

## 3. SMTP delivery diagnostic

The diagnostic sends exactly one minimal test email only when explicitly requested. Run it from the production API container so it uses that container's configured SMTP environment:

```bash
cd backend
docker compose exec api python test_smtp_delivery.py --send --to ops@example.com
```

Replace the recipient with a mailbox you control. The command verifies SMTP connectivity, TLS/STARTTLS, authentication, and server acceptance. **It does not prove inbox placement**: confirm the message arrived and check spam/quarantine. The script prints no password and emits a sanitized failure. Never run it without an intentional recipient; SMTP providers may charge or rate-limit.

## 4. Physical Android device validation

Android debug APK assembly and an activity-launch smoke instrumentation test on an Android emulator are part of CI. A physical phone test is still necessary for OS permissions, battery policy, local networking, camera/microphone, notification behavior, and OEM restrictions.

On a trusted Windows machine with Android platform-tools and the signed/staging APK:

```powershell
adb devices
adb install -r path\to\app-debug.apk
adb logcat -c
```

Use a staging account and staging API URL. Check and record each:
- App installs, starts, logs in, and survives force-stop/relaunch.
- QR pairing approval succeeds once; expired/denied pairing cannot link a device.
- Device unlink/revoke invalidates subsequent authenticated requests.
- Microphone/camera/screen permissions are requested in context; deny/revoke is handled safely.
- Notification, background work, and network reconnect behavior are understood under the phone's battery settings.
- API unavailable/provider unavailable produces a safe recoverable UI state without falsely claiming action success.
- Account A's device/session cannot read Account B's data.
- No tokens, email codes, screenshots, or personal data appear in logcat.

Capture the device model, Android/HyperOS version, app version, test result, and sanitized logs. Do not include secrets or user screenshots.

## 5. Physical Windows desktop validation

On a staging Windows workstation with the signed desktop release:
- Install/launch/close/relaunch; check startup and shutdown without orphan processes.
- Verify configured API origin and TLS trust; readiness success/failure is surfaced correctly.
- Test login/account isolation, device authorization, permission approval and revocation.
- Disconnect/reconnect network; ensure bounded retries, safe error display, and no duplicate execution.
- Exercise app/window automation only on a harmless test target; approval-gated actions must not run after approval expiry or revocation.
- Check task receipts/ledger consistency and that UI does not announce success before a verified result.
- Verify update/rollback using a staging release channel only; never test destructive rollback on production data.
- Confirm logs avoid tokens, screen content, email addresses, and credentials.

Record Windows edition/build, desktop version, account type (test only), and each pass/fail. Run the project's automated desktop tests first; physical UI checks complement rather than replace CI.

## Completion evidence

A production operation is marked complete only when its evidence is attached to the release record:
- DNS/TLS/readiness: diagnostic JSON and date.
- Restore drill: archive identifier, staging destination, integrity/application-level results, elapsed time, and measured RPO/RTO.
- SMTP: sanitized command result plus confirmation received at the controlled mailbox.
- Android and Windows: device/OS/build details and completed checklist.

CI is not a substitute for live DNS, actual mailbox receipt, or physical device testing. Never mark these rows passed based only on CI.
