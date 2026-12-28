# Milestones and validation ledger

Implementation date: 2026-12-28. This ledger distinguishes code present from executed checks. No push, publishing, external deployment, provisioning, or contact with another enrolled device has occurred.

## Milestone 1 — Linux → API → PostgreSQL → terminal

Implemented: typed v1 telemetry, real proc/sys/psutil collectors, hwmon/AMD sensors, PostgreSQL schema/migration, inventory/history API, searchable Textual dashboard, CPU/RAM/interface-rate charts, explicit unavailable reasons and isolated synthetic demo.

Run:

```sh
make setup demo
# Separate terminal/session for real telemetry:
cp .env.example .env
uv run python scripts/init_env.py
make up
set -a; . ./.env; set +a
make enroll-device NAME='CachyOS workstation'
# Set HOMEMON_DEVICE_ID and HOMEMON_DEVICE_TOKEN from that response.
uv run --locked homemon agent
# Another terminal with operator environment:
make dashboard
```

Executed: actual Linux collection on this CachyOS host; loopback HTTP ingestion into disposable PostgreSQL; headless LIVE Textual reads from that API and asserts the real enrollment appears. This is an actual vertical-path check, not demo-only evidence. PostgreSQL was supplied temporarily by [pgserver](https://pypi.org/project/pgserver/) outside project dependencies because Docker is unavailable here. No sensor output or credentials were committed. `docs/dashboard-demo.svg` contains synthetic demo data only.

Repeat on a disposable PostgreSQL database:

```sh
export HOMEMON_INTEGRATION_DATABASE_URL='postgresql+psycopg://USER:PASSWORD@127.0.0.1:5432/DISPOSABLE_DB'
make vertical-smoke
```

## Milestone 2 — enrollment and reliable delivery

Implemented: administrator enrollment, per-device random credential digests, immediate rotation/revocation, HTTPS enforcement outside loopback, persistent bounded SQLite FIFO, oldest-sample eviction logs, timeout/backoff/jitter, shutdown, idempotent duplicate detection, conflicting-ID rejection, timezone/skew/retention validation, capture-order history, counter reset handling, stale contact and configurable numeric alert rules. One upper threshold plus stale timeout per device is supported.

Run:

```sh
make lint typecheck test
uv run --locked homemon alert --device-id UUID --metric cpu.utilization --threshold 90 --stale-after 120
uv run --locked homemon rotate --device-id UUID
uv run --locked homemon revoke --device-id UUID
make integration-test  # disposable PG URL as above; destructive migration roundtrip
```

Executed: 15 unit/API/collector/UI tests pass; PostgreSQL migration up/down/up, schema-drift check, readiness, ingestion, duplicate and history tests pass. Tests cover device-scoped credentials, revocation/rotation, future/old/naive timestamps, schema version rejection, 1 MiB body cap, out-of-order captures, alert changes, durable FIFO eviction/reopen, counter resets, sensor fixtures, retention/offline recovery, RAPL energy deltas/reset, read-only iw command and demo search/detail. Strict mypy and Ruff pass. The latest Starlette emits a TestClient/httpx deprecation warning; current tests pass. A fault-injected outage test verifies continued collection and bounded buffering; shutdown between queued requests preserves pending records. A real multi-hour outage/systemd integration test has not run.

## Milestone 3 — delivery, observability and operations

Implemented: lockfile, wheel/sdist, non-root API image, development override, loopback-only Compose, private Caddy TLS option, environment-specific Ansible roles, host agent systemd unit, backup timer/retention/checksums/restore verification, immutable-digest deployment lock and app rollback, platform metrics, Grafana dashboard, Prometheus alert rules, PR/main/release workflows, SHA image promotion, SBOM/provenance, protected-production environment selection and operations/security documentation.

Run:

```sh
make infra-check
uv build --no-sources
make build                 # requires Docker daemon
make backup
set -a; . ./.env; set +a
bash scripts/verify-restore.sh backups/homemon-TIMESTAMP.dump
make deploy-staging IMAGE='ghcr.io/OWNER/REPO@sha256:64_HEX_DIGEST'
```

Executed: YAML lint, Ansible syntax and lint, shell syntax, Compose configuration validation, wheel and sdist builds, and installed dependency vulnerability audit (no known vulnerabilities reported). Gitleaks scans the committed history locally. Exact final run results are recorded below.

Not executed/blocked: Docker daemon is unavailable (socket inaccessible in sandbox; absent outside it), so container build/start, Compose backup/restore, Caddy certificate bootstrap, Prometheus/Grafana rule runtime and deployment/rollback execution have not run. GitHub workflows have not run remotely; GHCR/SBOM/attestation publishing and release promotion have not occurred. No server inventory, deployment credentials, GHCR permissions or protected production approval policy have been configured here. No Ansible provisioning/deployment has been attempted. These are required before production use.

Remaining product scope: Windows/NVIDIA/router/smart-plug adapters, per-mount storage utilization, alert notifications/event history, multi-user RBAC and distributed reporting limits. These are documented limitations, not claimed implementations. No full-stack resource measurements are available; limits and sizing guidance are estimates. Grafana covers platform health; device telemetry history is in the terminal dashboard. Prometheus rules need your existing notification receiver to deliver messages.

## Initial local results

- `make lint typecheck infra-check`: passed (Ruff, strict mypy, YAML, Ansible syntax/lint, each shell script syntax and Compose config).
- `pytest -q` with a disposable PostgreSQL URL: 16 passed (15 unit/API/collector/UI, 1 PostgreSQL integration).
- `python scripts/vertical_smoke.py`: passed against disposable PostgreSQL with actual local collection and a live headless dashboard.
- `uv build --no-sources --offline`: wheel and sdist built successfully using the cached, pinned build backend.
- `pip-audit --local --skip-editable`: no known vulnerabilities reported for the locked installed environment.
- Local actionlint: passed with the custom deployment-runner label declared; optional shellcheck/pyflakes adapters were disabled.
- Local Gitleaks v8.24.3: no leaks in committed history.
- Known tool warnings: Starlette TestClient/httpx deprecation and Ansible's upstream DSA-import deprecation. No application test failure remains.
- Docker/runtime and remote-delivery items remain unexecuted as listed above; these local results do not assert CI or production success.


## Subsequent CachyOS Docker validation

The later local run supersedes the Docker blocker above. Docker Engine 29.10.2 built the Compose application and started PostgreSQL, the API, Caddy, Prometheus, node exporter and Grafana. Alembic exited successfully. Verified HTTPS readiness with the local CA, both scrape targets, nine rules via promtool, the provisioned Grafana dashboard API and the backup timestamp metric. The installed Linux agent sent three real samples and the live headless Textual test checked inventory and CPU history. A Compose dump restored into a disposable database showed one device and three samples. Authenticated inventory and latest history agreed. A separate native PostgreSQL drill rejected a corrupted copy and checked cleanup. Remote delivery and application rollback remain untested.


## Local security review

18 tests passed with PostgreSQL, followed by the Linux HTTP and live Textual smoke test. The migration round trip now requires CREATEDB and uses a random child database. Unit test maintenance uses temporary SQLite databases. Local checks covered actionlint, Ruff, mypy, Ansible, Compose, shell syntax, pip-audit, Gitleaks, Python packaging, Docker build, telemetry and restore. The metrics credential was denied inventory access on the running server. Both Prometheus targets were up. The local branch is master. Delivery triggers only on main and release tags. Remote Actions and protected environment configuration remain unverified.
