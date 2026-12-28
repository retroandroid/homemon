# One-server deployment

## Before deploying

Use a dedicated Debian/Ubuntu server with systemd, Compose v2, and private network access. The Ansible prerequisites role targets apt-based servers; the CachyOS machine can run the host agent directly. No external deployment has been attempted. Validate `docker compose build`, health smoke, backup and restore in a disposable environment first.

Development uses `homemon:local`, localhost ports and local secrets. Staging uses `/opt/homemon-staging`, project `homemon-staging`, API port 8001, Grafana 3001 and Prometheus 9091. Production uses `/opt/homemon`, project `homemon-production`, API 8000 and standard observability ports. Separate database volumes, credentials and enrollment IDs are mandatory. Profiles are opt-in; enabling both TLS ingresses requires distinct ports/addresses or a separately configured ingress.

```sh
cp infra/ansible/inventory.example.yml infra/ansible/inventory.yml
# Edit ansible_host/user; use a verified SSH host key, not host_key_checking=False.
cd infra/ansible
uv run --project ../.. ansible-vault create vault.yml
# Add independently generated vault_postgres_password, vault_admin_token,
# vault_grafana_password. Use URL-safe hexadecimal values.
cd ../..
make deploy-staging IMAGE='ghcr.io/OWNER/REPO@sha256:64_HEX_DIGEST'
```

The playbook installs prerequisites, creates protected directories, copies Compose/scripts/observability config, writes Vault secrets, installs a daily backup timer, starts PostgreSQL, and deploys under a file lock. It pulls the immutable image, backs up, migrates, then starts the API with a health wait. A failed health check restores the prior application image; no database downgrade occurs. API process restart is Docker's `unless-stopped`, so the existing container returns after server reboot. Do not change database passwords on a running volume merely by editing `.env`; use PostgreSQL password rotation separately.

Ansible needs privilege escalation on the chosen server. Private GHCR images require a preconfigured root Docker credential helper or `docker login ghcr.io` using a least-privilege read-packages credential. Do not put registry passwords in inventory. The playbook does not manage the server firewall or SSH configuration; retain private bindings and review server access independently. It does not install a privileged GitHub runner for you.

## Private TLS and remote enrollment

On the server, explicitly select a private address in `.env`:

```sh
# Set BOTH in .env (replace with your server's private IP):
# HOMEMON_LAN_IP=192.168.1.10
# HOMEMON_TLS_HOST=192.168.1.10
docker compose --profile tls up -d ingress edge
# Export the internal CA root for trusted transfer to enrolled clients:
docker compose cp ingress:/data/caddy/pki/authorities/local/root.crt ./homemon-ca.pem
```

HAProxy accepts TCP connections on loopback:8443 and forwards admitted sessions to Caddy on the private Compose network; remote access requires the explicit private address above. Caddy presents a certificate for the configured HOMEMON_TLS_HOST through its [internal CA](https://caddyserver.com/docs/automatic-https#local-https). Verify the copied CA fingerprint locally and transfer it securely. On clients set `SSL_CERT_FILE=/etc/homemon/ca.pem` and `HOMEMON_URL=https://SERVER_PRIVATE_IP:8443`. Restrict ingress to enrolled devices/VPN peers with your existing firewall policy. A private DNS name and externally managed certificate can replace the Caddy internal-CA config; never silently expose a public listener.

Use an operator SSH session for enrollment; write its one-time response into `/etc/homemon/agent.env`. Install a built wheel with a pinned/verified artifact checksum:

```sh
sudo useradd --system --home /var/lib/homemon-agent --shell /usr/sbin/nologin homemon-agent
sudo install -d -m 0755 /opt/homemon /etc/homemon
sudo python3 -m venv /opt/homemon/venv
sudo /opt/homemon/venv/bin/pip install ./homemon-0.1.0-py3-none-any.whl
sudo install -m 0600 infra/agent.env.example /etc/homemon/agent.env
# Edit the environment and install the trusted CA before enabling the service.
sudo install -m 0644 infra/homemon-agent.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now homemon-agent
```

The wheel is architecture-independent Python; psycopg/pydantic dependencies need wheels appropriate for the host. Release packages include all application entry points; agent installations are not yet trimmed into a separate dependency-extra distribution. For a reproducible source installation use `uv sync --locked --no-dev` with the release source and lockfile. Do not install the administrator token on an agent.

## Observability

```sh
sudo install -d -m 0755 /var/lib/node_exporter/textfile_collector
# .secrets is ignored; for local use create it and derive the metrics token without printing it:
set -a; . ./.env; set +a
uv run python scripts/metrics_secret.py
docker compose --profile observability up -d
```

Ansible creates this secret automatically. Prometheus, Grafana and node exporter are opt-in. Grafana is provisioned with a platform-health dashboard. Device history stays in PostgreSQL and the terminal UI. Prometheus rules are included but no Alertmanager/notification receiver is configured; inspect firing rules at Prometheus or connect your existing alert routing. Monitor exporter health and backup presence. Local backups are insufficient against disk loss; add encrypted off-server copies and test restoration.

## Connectivity choices

1. Manual `make deploy-staging` over SSH from a trusted operator workstation: smallest trust surface, no runner on the server.
2. A dedicated self-hosted deployment runner on the private network, locked to trusted main/release workflows. It requires preinstalled Ansible and `/opt/homemon-ci/bin/python` with the verified current application package for remote smoke tests; inventory, encrypted Vault files and Vault password live under `/etc/homemon`. Never accept untrusted PR jobs on this runner.
3. GitHub-hosted jobs through a short-lived VPN/SSH gateway with scoped credentials: avoids a persistent runner, but adds network identity and key lifecycle work. The provided workflows do not assume this connectivity or configure it automatically.

Enable staging/production workflow flags only after choosing and configuring connectivity. Running Compose directly remains the modest home-server path.
