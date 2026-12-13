# CHERRY AI single-node production deployment

This is the first production deployment profile for a **single API instance**. It uses persistent SQLite databases and a persistent account-upload volume. It is not a horizontally scalable PostgreSQL deployment.

## Production preflight

Before starting the stack, copy `.env.production.example` to `.env` in this directory and replace every placeholder. Then run the production configuration gate (the validator reads `.env` and lets exported process values override it):

```bash
python validate_production_config.py
```

Run it from the `backend/` directory. It checks strict multi-tenant mode, real DNS/HTTPS origins, matching public API and deployment hostnames, long, distinct secrets, provider configuration, SMTP delivery, and explicit CORS origins. It never prints secret values. The command must exit successfully before deployment.

The Compose profile reads the same `.env` file. Do not use the sample placeholder values in a live deployment. Set `VOSI_API_IMAGE` to a unique release tag for every deployment; `latest`, `local`, and `dev` are rejected.

## What the stack provides

- Python 3.12 API container running as a non-root user
- Persistent volume for agent tasks, account identity, companion memory, screen history and account screenshots
- Caddy reverse proxy with automatic HTTPS certificates for the configured domain
- Liveness and readiness probes
- Explicit CORS allow-list
- Strict multi-tenant mode, which requires account sessions on legacy screen/history/task APIs and disables shared local-only Gmail, browser-bridge, WhatsApp and letter-file integrations
- Restart policy and Docker health checks

## Deploy

1. Provision a Linux VM with Docker Engine and the Docker Compose plugin.
2. Point the DNS A/AAAA record for `VOSI_DOMAIN` to the VM. Allow inbound TCP ports 80 and 443 (and UDP 443 for HTTP/3).
3. Copy `.env.production.example` to `.env` in this directory and configure real values. Use a long random `VOSI_AGENT_TOKEN`, a separate random `VOSI_IDENTITY_CHALLENGE_SECRET` of at least 32 characters, a real AI provider key, and SMTP credentials.
4. Set `VOSI_DOMAIN` and `VOSI_CORS_ORIGINS` to the real API domain and exact frontend origins. Never use `*` in production.
5. Run `python validate_production_config.py` and resolve every error before proceeding.
6. Ensure the desktop and mobile clients send `X-VOSI-Account-Token` when calling legacy `/ask`, `/screen`, `/history`, `/workflow`, `/state`, `/task`, `/awareness`, and companion-memory routes. Do not launch hosted multi-user traffic until this client integration has been tested.
7. For the first deployment only, start the stack with the versioned image tag:

   ```bash
   docker compose up -d --build
   ```
8. For later API updates, set a new `VOSI_API_IMAGE` tag in `.env` and run `bash deploy_production_update.sh`. The script verifies configuration and builds the new image while the old API remains live. It then briefly stops API writes so the independent SQLite databases can be backed up at a consistent point, runs and validates the backup using the new hardened backup utility, restarts the old API, and switches to the new release. It checks HTTPS readiness and attempts rollback to the previous image if container recreation or readiness fails. The backup window causes temporary API downtime; if backup creation or verification fails, the script attempts to restart the previous API and aborts the update. It never automatically restores or deletes database data. It updates only the API container; desktop and Android releases remain separate signed, user-approved release processes. Database changes must remain additive/backward-compatible until a separately versioned migration and restore process is validated.
9. Check status and readiness:

   ```bash
   docker compose ps
   docker compose logs -f api
   curl https://$VOSI_DOMAIN/health/ready
   ```

For a detailed live DNS/TLS/readiness diagnostic, use `python check_production_endpoint.py --url https://$VOSI_DOMAIN` from an operator machine. For a controlled mailbox delivery test, run `docker compose exec api python test_smtp_delivery.py --send --to <mailbox-you-control>`; it sends one minimal email only after the explicit `--send` opt-in. Verify actual inbox delivery separately. See [Phase 13 final operations validation](../docs/PHASE13_FINAL_OPERATIONS_VALIDATION.md) for the isolated restore drill and physical Android/Windows checklists.

## Performance and resource baseline

The API enforces a 16 MB maximum HTTP request body; the screen-image endpoint keeps its stricter 8 MB image limit. Run a repeatable health-path baseline after deployment and after infrastructure changes:

```bash
python benchmark_api.py --base-url https://$VOSI_DOMAIN --requests 200 --concurrency 8
```

The benchmark reports p50/p95/p99 latency, throughput, and errors for liveness and readiness only; it does not send prompts, screen images, or user data and is not an AI workload benchmark. Repeat it under comparable load and compare p95/error rate rather than relying on a single run. During a representative workload, use `docker stats --no-stream api` to record container CPU and memory; CI does not impose machine-dependent latency thresholds.

## Persistence and backups

All application SQLite databases and account screenshots are stored in the `vosi_data` named volume mounted at `/data`. Back up this volume regularly, encrypt backups, and test restores before upgrades. Stop the API or use SQLite's online backup mechanism for consistent snapshots; do not copy a live SQLite database file with an ordinary file copy.

Keep one API replica. SQLite is the supported store in this deployment profile; multiple API replicas or multiple cloud workers sharing this volume are not supported. Do not put the SQLite volume on an unreliable network filesystem.

## Security operations

- Terminate public TLS at Caddy; do not publish port 8001 directly.
- Keep `.env` outside source control and restrict VM access.
- Rotate account, agent and provider credentials if exposed.
- Configure firewall access to only ports 80/443 and administrative SSH.
- Monitor `/health/live`, `/health/ready`, container restarts, disk usage and database backup success.
- The cloud-worker lease API accepts an authenticated `X-VOSI-Account-Token` in multi-tenant mode and scopes claims, heartbeats, results and expired-claim recovery to that account. Leave `VOSI_CLOUD_WORKER_TOKEN` empty to keep this API disabled. When enabling the optional `cloud-worker` Compose profile, configure a separate 32+ character worker secret and a dedicated account session; the production preflight rejects placeholders, reused secrets and a missing account session. Keep both credentials in a secret store and do not share one worker session between accounts.
- Gmail, WhatsApp, the legacy browser bridge and shared letter-file routes remain disabled in multi-tenant mode until account-specific connector authorization is implemented.

## Failure handling and retries

- OpenAI-compatible provider requests use a 35-second timeout with SDK retries disabled. The configured provider chain is attempted once per unique endpoint/model; failures expose only provider names and exception types, never API keys or raw exception messages.
- SMTP approval delivery uses a 15-second connection timeout and returns a sanitized gateway error when delivery fails.
- SQLite connections use a 10-second busy timeout. Persistent lock/contention failures should be investigated rather than retried indefinitely.
- Cloud-worker leases are bounded to 30–900 seconds. Only low-risk reversible capabilities may be requeued after expiry; claims requiring approval or with ambiguous/high-risk outcomes remain for manual reconciliation.
- Agent retries are server-controlled, limited to allow-listed idempotent capabilities, at most two attempts, with bounded backoff. The worker-supplied retry flag cannot authorize a retry.

## Current production limits

- SQLite single-instance only; PostgreSQL migration and multi-instance coordination are not included.
- Screen frame buffers and live context are per-process memory and reset on restart. Durable screen metadata and task events survive in the volume.
- Android WorkManager remains best-effort and does not guarantee real-time background execution after force-stop or aggressive battery restrictions.
- Physical Android, Windows, Chrome and production-domain tests are still required.
- This configuration does not deploy itself to a cloud provider; a VM, DNS name, secrets and SMTP account must be supplied by the operator.
- The optional `cloud-browser-worker` Compose profile runs the generic Playwright worker process, but it does not supply a complete task-specific browser adapter or independently authorize high-risk actions. It must use an approved browser automation adapter, validate receipts and store its account session securely. The API lease endpoint alone does not perform web actions.

## Secure QR account pairing

The web-to-Android QR flow is registered at `/identity/pairing` and requires an already verified CHERRY AI account on the web side.

- Set `VOSI_PUBLIC_API_URL` to the public API origin. It must be reachable from the Android phone and from the browser used to open the approval email.
- Keep the existing SMTP variables configured. The API sends a device-approval email after the QR is scanned.
- The frontend must be served from an origin listed in `VOSI_CORS_ORIGINS`. Configure its API URL in the web pairing panel; production deployments must use HTTPS.
- The QR credential expires after 2 minutes and can be scanned once. The email approval expires after 5 minutes. Opening the approval page is read-only; the owner must press **Approve device** or **Deny**.
- The Android app stores the returned device credential encrypted with Android Keystore. Device bearer tokens, QR tokens, email approval tokens and polling tokens are not stored in plaintext by the API.

For local LAN testing, start the backend with `--host 0.0.0.0`, use the computer's LAN address (not `127.0.0.1`) as the web API URL so the Android phone can reach the backend, and allow the backend port through the firewall only on the trusted network. If `VOSI_PUBLIC_API_URL` is unset, the approval link uses the API origin from the QR request. If you set it, use that same LAN origin. Do not use plain HTTP on public networks.

The end-to-end test must use a real verified account, reachable SMTP inbox, a browser session signed into that account, and a physical Android device with camera permission. Verify both approval and denial paths, QR expiry, duplicate scans, and that the device appears under `GET /identity/devices` only after approval.
