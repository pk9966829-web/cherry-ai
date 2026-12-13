# VOSI backup and recovery

The production Compose stack is single-node SQLite. This utility creates a compressed backup containing SQLite online-backup snapshots, account uploads, and a manifest. It deliberately excludes .env files, provider keys, account session tokens, and other secrets.

## Create a backup

From the backend directory, after configuring .env:

```bash
docker compose --profile backup run --rm backup
```

The archive is written to the host-mounted backups directory with mode 0600 by a root-owned, network-isolated backup container. Restrict access to the host root/backup operator, transfer it using a controlled privileged process, and store a second encrypted copy outside the VM. Do not commit backups to Git.

For a consistent point-in-time backup across all three independent SQLite databases, briefly stop API writes before running the backup:

```bash
docker compose stop api
docker compose --profile backup run --rm backup
docker compose start api
```

Without stopping writes, SQLite still gives each database a consistent individual snapshot, but the databases may represent slightly different moments.

## Verify a backup

Run the verifier before extracting or restoring any archive:

```bash
docker compose --profile backup run --rm --entrypoint python backup verify_backup_vosi.py /backups/vosi-backup-YYYYMMDDTHHMMSS.ffffffZ.tar.gz
```

The verifier rejects traversal paths, links, special files, undeclared content, oversized entries, invalid manifests, and corrupt SQLite snapshots. It reports only verified database names and upload-file counts. It does not extract files or modify the live data volume. The backup container runs isolated with no network, a read-only data mount, a read-only root filesystem, and a dedicated writable backup mount. Run verification inside that container so the host-root-owned mode-0600 archive does not need to be made world-readable:

## Restore procedure

1. Stop the API and cloud worker: docker compose stop api cloud-browser-worker.
2. Preserve the current vosi_data volume before replacing anything.
3. Extract the archive into a temporary directory and inspect vosi/manifest.json. Never extract an archive from an untrusted source.
4. Copy listed databases/*.sqlite3 files to their configured database paths in /data; restore account_uploads/ to VOSI_ACCOUNT_UPLOAD_DIR. Preserve ownership for the API container user.
5. Start the API and check /health/ready, account sign-in, chat history, task history and screen history before resuming traffic.

A backup is not proven until a restore has been rehearsed. Run a restore drill before production launch and periodically thereafter. Keep encrypted off-host copies and define a retention policy appropriate to your data.


## Data sensitivity and recovery objectives

The `secrets_included: false` manifest flag means deployment secret files and raw provider credentials are not packaged. The archive is **not free of sensitive data**: it contains application databases (including password hashes, session-token hashes, account records, and task history) and may contain private account uploads. Treat every archive as confidential, restrict access, and encrypt it before copying it off the VM.

A practical starting policy for a single-node deployment is one encrypted off-host backup every 24 hours with 30-day retention. That schedule gives at most a 24-hour recovery point objective (RPO) only when the backup completes and is monitored. A four-hour recovery time objective (RTO) may be used as an initial planning target, but it is not guaranteed until a timed restore drill demonstrates it. Record the actual measured restore time and adjust the target to the tested result.
