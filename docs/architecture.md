# Architecture and decisions

```mermaid
flowchart LR
    L[Read-only Linux proc/sys + psutil + iw] --> A[Host agent]
    A --> Q[Bounded SQLite FIFO]
    Q -->|HTTPS / device token / v1 samples| API[FastAPI]
    Admin[Operator / enrollment / alert rules] -->|HTTPS / admin token| API
    API --> PG[(PostgreSQL)]
    UI[Textual over SSH] -->|read API| API
    PG -->|capture-ordered history| API
    API -->|platform metrics| P[Prometheus]
    Node[Node exporter + backup textfile] --> P
    P --> G[Grafana]
    PG --> Backup[pg_dump / checksums / retention]
```

The server trusts only explicitly enrolled credentials. Each device is scoped to its own ingestion endpoint. Operators use a separate administrator credential for enrollment, inventory, history, alerts and revocation. The UI is an HTTP client and requires no direct database access. Device tokens are returned once and stored server-side only as SHA-256 digests of 256-bit random values. This is not a password database.

Telemetry is immutable, versioned JSON with indexed device and capture times. `(device_id, sample_id)` uniqueness provides retry idempotence; reuse with different content returns 409. Delayed samples are accepted inside retention; latest uses capture order, and last contact uses server receipt time. UTC-aware timestamps are required and future skew is limited to 60 seconds. Agent interface rates use monotonic elapsed time and reset after boot/counter discontinuities. Retention deletes up to 10,000 expired rows every 30 seconds in a worker thread; database vacuum and capacity must be monitored separately.

A FIFO holds at most the configured number of samples; the server caps request payloads at 1 MiB. The agent sends at most 100 queued records per collection cycle, uses 10-second HTTP timeouts and bounded full-jitter exponential retries (maximum 300 seconds), and collects while waiting for retries. On overflow it drops oldest samples and logs counts. A single HTTP request can extend a collection cycle; the configured interval is a minimum delay, not a hard real-time schedule. SIGTERM interrupts idle waits; in-flight HTTP phases have 10-second timeouts and the agent checks shutdown between queued requests. The durable SQLite queue survives restarts; dropped count is process-lifetime. Device revocation prevents new ingestion and retains history until retention expires.

## ADR 001: single API and PostgreSQL

One process plus PostgreSQL is sufficient for a modest enrolled home network. No broker, Kubernetes, or service mesh. Durable queues live on agents so the home server can reboot independently. SQLite is used only for agent buffering and isolated unit tests; deployed telemetry uses PostgreSQL and Alembic.

## ADR 002: host-installed collectors

Sensor visibility is best on the host, without privileged collector containers. psutil, procfs, read-only sysfs and the documented `iw dev IFACE link` command are the initial integrations. Collector is a typed protocol returning the common Sample schema. Windows, NVIDIA, router and smart-plug adapters must implement this interface with explicit capability/unavailability reporting. They are not implemented in this release.

## ADR 003: immutable application rollout, expand/contract database changes

Images are built and health-smoked once in required checks, uploaded as artifacts and promoted without rebuilding. Application rollback uses an already tested digest. Database rollback is not automatic: additive migrations must remain compatible with the previous application until a later contract release. See the operations runbook for incompatible changes.

## ADR 004: operator-focused access

A single operator role avoids an unfinished identity system. No multi-user RBAC, browser UI, or agent remote-execution API is included. For household sharing, put access behind an existing VPN and provision separate operator sessions; do not distribute the administrator token to untrusted users.
