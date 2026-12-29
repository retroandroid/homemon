# HomeMon

A self-hosted, read-only Linux monitoring platform with a terminal dashboard for SSH. Python, FastAPI, PostgreSQL, Textual, a host agent, and a single-server Compose deployment. The demo is entirely in memory and never posts fabricated data to the API.

## Run the terminal demo

Prerequisites: Linux, Python 3.12+, [uv](https://docs.astral.sh/uv/), and a UTF-8 terminal (recommended 120×35). Docker with Compose v2 is needed for the normal database/server path.

```sh
make setup
make demo
```

Use `/` to search, arrow keys to select a device, the history selector for CPU, RAM or interface traffic, `r` to refresh, and `q` to quit. Missing readings have reasons. Charts use the most recent 120 captured samples; they omit unavailable points, so spacing represents sample order rather than elapsed time.

## Run a real local server and enroll this host

```sh
cp .env.example .env
# Generate secrets into the local ignored file; nothing is printed.
.venv/bin/python scripts/init_env.py
make up
set -a; . ./.env; set +a
export HOMEMON_URL=http://127.0.0.1:8000
make enroll-device NAME='CachyOS workstation'
# The enrollment response prints a one-time device ID and credential.
# Save them in a separate mode-0600 agent environment file, then:
export HOMEMON_DEVICE_ID='UUID_FROM_RESPONSE'
read -rsp 'Device token: ' HOMEMON_DEVICE_TOKEN; echo
export HOMEMON_DEVICE_TOKEN
uv run --locked homemon agent
```

In another terminal, load `.env` and run `make dashboard`. Agent and UI use HTTP only on loopback. For a remote agent, enable the private TLS ingress and install its CA as described in [deployment](docs/deployment.md). Never set `verify=False`. The administrator credential belongs on the server/operator session, never on enrolled devices.

```sh
uv run --locked homemon collect  # one local read-only sample; no HTTP calls
uv run --locked homemon alert --device-id UUID --metric cpu.utilization --threshold 90 --stale-after 120
uv run --locked homemon rotate --device-id UUID
uv run --locked homemon revoke --device-id UUID
make down                     # preserves data; `down -v` destroys it
```

## Development and validation

```sh
make lint typecheck test infra-check
# Disposable PostgreSQL only: the role needs CREATEDB to run migrations in a temporary database.
export HOMEMON_INTEGRATION_DATABASE_URL='postgresql+psycopg://homemon:PASSWORD@127.0.0.1:5432/homemon_test'
make integration-test
make vertical-smoke  # collects only this host; disposable DB required
make build
```

For a host-run API, load your `.env`, run `docker compose -f compose.yaml -f compose.dev.yaml up -d db`, export `HOMEMON_DATABASE_URL="postgresql+psycopg://homemon:${POSTGRES_PASSWORD}@127.0.0.1:5432/homemon"`, then run `make migrate dev`. Compose runs migrations as a one-shot service before the API and exposes only loopback ports by default.

[Milestones and exact runnable commands](docs/status.md) distinguish implementation, local evidence and blocked external checks. [Architecture](docs/architecture.md), [configuration and API](docs/reference.md), [sensor support](docs/sensors.md), [security](docs/security.md), [deployment](docs/deployment.md), [CI/CD](docs/cicd.md), and [operations](docs/operations.md) cover the rest of the project.

This is an initial implementation, not a claim of production certification. Container execution, home-server deployment, backup restoration through Compose, and remote pipelines require validation on configured infrastructure before relying on the service.

For a local browser view, run `make web` and open
[HomeMon in your browser](http://127.0.0.1:8170/). The browser service binds to
loopback and uses the administrator credential from `.env` to fetch only
inventory and history. The browser never receives the API credential. Use
this local service on a trusted workstation where local users are allowed
to see the host telemetry. The SSH terminal dashboard remains available
with `make dashboard`.

For a guided first run on the home server, use `make server` from the
checkout. Open the browser dashboard and select **Setup**. Choose **Linux
device** to enroll a sender and get its device token and Bash setup command.
Enter the home server administrator token to authorize enrollment. The agent
command prompts for the device token and runs in the foreground. A device on
the LAN needs the private HTTPS endpoint and its trusted CA as described in
[deployment](docs/deployment.md). An SSH tunnel can use loopback HTTP instead.
