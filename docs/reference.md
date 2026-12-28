# Configuration and protocol

Settings are environment variables. `.env` is read by Compose, not automatically by host Python commands. `set -a; . ./.env; set +a` exports a trusted local file for host commands. Keep it mode 0600. Database passwords must be URL-safe hex in the supplied Compose template.

| Variable | Default / purpose |
|---|---|
| HOMEMON_DATABASE_URL | PostgreSQL SQLAlchemy psycopg URL; host default localhost/homemon |
| HOMEMON_ADMIN_TOKEN | Required random token, at least 32 characters; startup fails closed |
| HOMEMON_RETENTION_DAYS | 30, allowed 1–3650; up to 10,000 expired rows deleted every 30 seconds |
| HOMEMON_DEPLOYMENT / HOMEMON_VERSION | development / 0.1.0; platform build metric |
| HOMEMON_URL | Client URL, localhost:8000; remote URLs must use HTTPS |
| HOMEMON_DEVICE_ID / HOMEMON_DEVICE_TOKEN | Agent-only enrolled identity |
| HOMEMON_REPORT_BURST | Shared maximum credit per device, default 120 requests |
| HOMEMON_REPORT_INTERVAL_MS | Milliseconds per credit, default 500. Use identical values across workers |
| HOMEMON_INTERVAL | 10 seconds, minimum 1 |
| HOMEMON_BUFFER_CAPACITY | 1440 samples; oldest-first eviction |
| HOMEMON_STATE | agent-buffer.db; systemd uses /var/lib/homemon-agent/buffer.db |
| SSL_CERT_FILE | Private CA PEM for httpx, if using internal TLS |
| POSTGRES_PASSWORD / GRAFANA_PASSWORD | Compose-only secrets, independent random hex values |
| HOMEMON_IMAGE | Local homemon:local, or immutable GHCR digest in deployment |
| HOMEMON_API_PORT | 8000, staging 8001; loopback only |
| HOMEMON_LAN_IP | 127.0.0.1; explicitly bind private ingress for LAN agents |
| HOMEMON_TLS_HOST | localhost; explicit DNS name or IP for the internal TLS certificate |
| PROMETHEUS_PORT / GRAFANA_PORT | 9090 / 3000; loopback only |
| BACKUP_RETENTION_DAYS | 14 days |
| HOMEMON_TEXTFILE_DIR | Optional host node-exporter textfile directory |

`homemon agent --interval N --capacity N --state PATH` overrides the corresponding defaults. CLI tokens can be passed with `--token` but environment/file loading avoids shell history/process argument disclosure.

## API

OpenAPI is available at `/docs` on your own server. The metrics endpoint requires a dedicated metrics bearer token. All v1 endpoints except ingestion require `Authorization: Bearer ADMIN_TOKEN`. Ingestion requires the credential for that path's enrolled device. TLS terminates at Caddy; direct loopback HTTP is local-development/operator only.

| Method and route | Behavior |
|---|---|
| GET /health/live | Process alive; no auth |
| GET /health/ready | Checks migrated database access; no auth |
| GET /metrics | Authenticated Prometheus platform metrics |
| POST /v1/devices | `{ "name": "workstation" }`, returns ID and one-time token |
| GET /v1/devices | Overview, latest capture, last contact, alert state |
| POST /v1/devices/{id}/rotate | Immediately replaces device credential; revoked devices cannot rotate |
| DELETE /v1/devices/{id} | Revoke future ingestion; history remains |
| PUT /v1/devices/{id}/alert | `{ "metric":"cpu.utilization", "threshold":90, "stale_after_s":120 }` |
| POST /v1/devices/{id}/samples | Version 1 Sample; accepted or duplicate; conflict on ID reuse |
| GET /v1/devices/{id}/history?limit=120 | Capture-ordered recent history, capped at 1000 |

The alert rule is one upper-bound scalar rule plus stale timeout per device. Rules evaluate on inventory reads; no notification delivery or durable alert-event log is implemented. Revoked devices remain explicitly marked. Missing sensors never trigger a numeric threshold.

## Telemetry v1

The authoritative typed schema is `src/homemon/shared/schema.py`. Generate its JSON Schema with:

```sh
uv run python -c 'import json; from homemon.shared.schema import Sample; print(json.dumps(Sample.model_json_schema(), indent=2))'
```

Sample fields: `schema_version=1`, UUID `sample_id`, timezone-aware `captured_at`, `boot_id`, nonnegative `uptime_s`, hardware `specs`, named `readings`, `interfaces`, and `agent_status`. A reading has finite value or null with an explanation, unit, exact source, measured/estimated kind and component/wall scope. Interface counters are nonnegative raw byte totals; rates are null until a valid delta exists. Wi-Fi PHY link speed is distinct from byte throughput. Agent queue gauges are platform health, not physical sensor data. Unsupported schema versions and invalid timestamps return 422; payloads over 1 MiB return 413. Authenticate through TLS; telemetry is not encrypted at rest by this application.

Authenticated, schema-valid telemetry attempts consume one credit, including retries, conflicts and expired timestamps. When no credit remains, the server returns HTTP 429 with Retry-After in seconds. The agent keeps the sample queued and retries on a collection cycle after the delay. Inventory and dashboard refreshes use separate endpoints and consume no telemetry credit. Migration 0002 adds one nullable timestamp to each device. Upgrade the schema before rolling out the API.
