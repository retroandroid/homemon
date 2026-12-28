# Operations, backup, restore and incident runbooks

## Daily operation

Check `/health/ready`, the platform dashboard, ingestion delay, stale devices, storage and backup timestamps. Agent queue pressure is last reported and can underestimate an offline host; inspect `journalctl -u homemon-agent` for current depth/evictions. No queue can cover an unlimited outage. Default capacity covers roughly four hours at ten-second collection before evicting oldest samples (request time can extend the interval).

Run a restore verification at least monthly and before every incompatible migration. Keep a current operator credential separately from backups. Inspect structured API request IDs when correlating failures. Hardware inventory can be sensitive; restrict backups and terminal access.

## Backup

```sh
cd /opt/homemon
sudo HOMEMON_DIR=/opt/homemon bash scripts/backup.sh
sudo systemctl status homemon-backup-production.timer
sudo journalctl -u homemon-backup-production.service
```

The script locks concurrent backups, uses PostgreSQL custom-format pg_dump, writes atomically, creates SHA-256 checksums, retains 14 days by default, and updates a node-exporter success timestamp only after success. A partial `.tmp` file does not count as success. The Ansible timer runs daily at 03:00 server local time with up to 15 minutes jitter. Checksums detect accidental corruption, not malicious tampering. Store an encrypted copy off-server; encryption/transport credentials belong in your existing backup system, not this repository.

## Executable restore verification

```sh
cd /opt/homemon
set -a; . ./.env; set +a
bash scripts/verify-restore.sh backups/homemon-YYYYMMDDTHHMMSSZ.dump
```

This creates a disposable database on the same PostgreSQL server, validates the checksum, restores with `pg_restore --exit-on-error`, checks schema and counts, then runs API readiness/inventory queries against that database. A trap removes only the disposable database. It does not replace production or publish fake samples. It requires free space for a second copy and the current API to be compatible with the backup's schema. For an older backup, use the matching image digest. Copy the dump and its .sha256 sidecar together. Verification hashes the selected dump even if its original path has changed.

`make restore FILE=... TARGET=restore_test` requires an already-created explicit target and refuses the production database name. Never test restoration on the only copy of your data.

## Database loss and deliberate cutover

1. Stop API ingress/agent reporting; agents continue bounded buffering. Preserve the damaged database volume and logs.
2. Restore the last verified backup into a new named database with `createdb` and `scripts/restore.sh`. Do not overwrite the damaged volume.
3. Validate with matching application image and check schema/version, row counts and recent history. Migrate only after a backup of the recovered database and compatibility review.
4. Change the application database URL to the recovered database, start API, verify authenticated inventory, then enable agents. Compose's fixed `homemon` URL must be updated deliberately for this cutover; never silently rename/drop production data.
5. Reconcile samples newer than the backup, confirm duplicate behavior, and write the recovery timeline. Lost samples outside agent buffers cannot be recovered by inventing readings.

## Application rollback

```sh
cd /opt/homemon
sudo HOMEMON_DIR=/opt/homemon bash scripts/rollback.sh
```

The script holds the deployment lock and starts `previous-image` by immutable digest, preserving the database. It updates the active image setting and records the failed image. Automatic deployment rollback only covers a failed container health wait; investigate functional failures with the smoke test and perform this manual rollback. On a first deployment there is no prior image; repair or redeploy explicitly.

Migrations must use expand/contract: add nullable/defaulted columns and new tables, deploy compatible readers/writers, and remove old structures in a later release after the rollback window. CI checks schema drift and a temporary database down/up cycle; this does not prove cross-version application compatibility. A destructive migration requires a maintenance window, verified backup, pinned old image, compatibility tests and an explicit restore/cutover plan. Never run `alembic downgrade` automatically during rollback. Restoring a backup loses subsequent data and needs operator approval on the real server.

## Incident triage and troubleshooting

| Symptom | Checks / action |
|---|---|
| API unready | `docker compose ps`, logs, database `pg_isready`, migrated schema, free disk; database failures return 503 |
| Agent 401 | Confirm device ID/token pairing and revocation; rotate via operator session and restart agent |
| Agent TLS failure | Check DNS/IP, clock, certificate SAN and SSL_CERT_FILE trust; never bypass verification |
| Timestamp rejected | Correct NTP on host; samples older than retention or >60s ahead are discarded with an explicit log |
| Queue grows | Server reachability, auth, latency, retention window; oldest evictions are irreversible |
| Missing sensors | hwmon driver, file access, `/sys/class/drm`, optional iw; preserve N/A reasons |
| CPU/RAM history empty | Enroll/start agent, inspect last contact and capture timestamps; demo is isolated |
| First/reset interface rate absent | Expected until a valid second delta; never treat counter reset as traffic |
| Backup alert | Timer logs, permissions, disk space, Docker daemon and pg_dump; rerun and verify restore |
| Prometheus cannot scrape | Run `uv run --env-file .env python scripts/metrics_secret.py`, inspect metrics auth; restart after rotation |
| Docker permission denied | Configure Docker access deliberately; Docker group is root-equivalent. This is not an agent requirement |
| Container OOM | Inspect resource limits and sample size/history load; measure before raising limits |
| Database growth | Retention job/database errors, vacuum and indexes; deletion frees space for reuse but may not shrink files |

Performance numbers are not capacity promises. No full server resource benchmark has run here because the Docker daemon is unavailable. The configured caps are planning bounds (API 256 MiB, PostgreSQL 512 MiB, optional observability plus TLS about 896 MiB), not measured RSS. Start with 2 CPU cores, 2–4 GiB RAM and SSD space, then measure ingestion volume and query latency. JSON sample size depends strongly on the number of sensors/interfaces. Estimate storage as sample bytes × enrolled hosts × 86400 / interval × retention, then add database/index/WAL/backup overhead; confirm with `pg_total_relation_size`, not the estimate alone.


For local Compose use, set `HOMEMON_TEXTFILE_DIR=./.secrets/textfile` in .env and create that directory before starting node exporter. Run `make backup` to publish the success timestamp there. Run `bash scripts/verify-restore.sh backups/NAME.dump` from the checkout. Compose supplies the database credentials inside the API container.

For a native PostgreSQL drill with the same homemon database and role, set `HOMEMON_NATIVE_PG=1`, `PGHOST`, `HOMEMON_DIR`, `HOMEMON_DATABASE_URL` and `HOMEMON_ADMIN_TOKEN`. Use a matching PostgreSQL client toolset and the project Python environment. The role needs CREATEDB for disposable verification.
