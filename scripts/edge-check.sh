#!/usr/bin/env bash
# Run only against an isolated loopback Compose project.
set -euo pipefail
src=$PWD
work=$(mktemp -d)
cd "$work"
mkdir infra
cp "$src"/infra/{Caddyfile,haproxy.cfg} infra/
cp "$src/compose.yaml" .
cp "$src/.env.example" .env
python3 "$src/scripts/init_env.py"
export COMPOSE_PROJECT_NAME="hmedge$RANDOM$RANDOM" COMPOSE_PROFILES=tls
export HOMEMON_API_PORT=0 HOMEMON_TLS_PORT=0 HOMEMON_LAN_IP=127.0.0.1 HOMEMON_TLS_HOST=localhost
export HOMEMON_EDGE_CONCURRENT=2 HOMEMON_EDGE_RATE=6
cleanup() {
  if [[ $? != 0 ]]; then docker compose logs --tail 20 edge ingress; fi
  docker compose down -v
  cd "$src"
  python3 -c 'import shutil,sys; shutil.rmtree(sys.argv[1])' "$work"
}
trap cleanup EXIT
docker compose up --no-build -d --wait --wait-timeout 90
docker compose exec -T edge haproxy -c -f /usr/local/etc/haproxy/haproxy.cfg
docker compose cp ingress:/data/caddy/pki/authorities/local/root.crt ca.pem
address=$(docker compose port edge 8443)
python3 "$src/scripts/check_edge.py" "${address##*:}"
