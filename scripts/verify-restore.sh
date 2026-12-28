#!/usr/bin/env bash
set -euo pipefail
db=(docker compose exec -T db)
if [[ ${HOMEMON_NATIVE_PG:-0} == 1 ]]; then
  : "${PGHOST:?Set PGHOST for native PostgreSQL}"
  db=()
fi
file=${1:?Usage: verify-restore.sh backup.dump}
target="restore_verify_$(date +%s)"
"${db[@]}" createdb -U homemon "$target"
trap '"${db[@]}" dropdb -U homemon "$target"' EXIT
bash scripts/restore.sh "$file" "$target"
"${db[@]}" psql -v ON_ERROR_STOP=1 -U homemon -d "$target" -c 'SELECT version_num FROM alembic_version; SELECT count(*) AS devices FROM devices; SELECT count(*) AS samples FROM telemetry;'
# Verify restored DB through application readiness and authenticated API without writing samples.
api=(docker compose run --rm --no-deps -T api)
if [[ ${HOMEMON_NATIVE_PG:-0} == 1 ]]; then api=() ; fi
"${api[@]}" python - "$target" <<'PYTHON'
import os
import sys
from sqlalchemy.engine import make_url
from fastapi.testclient import TestClient

url = make_url(os.environ["HOMEMON_DATABASE_URL"]).set(database=sys.argv[1])
os.environ["HOMEMON_DATABASE_URL"] = url.render_as_string(hide_password=False)
# Upgrade only the disposable restore to the current API schema.
from alembic import command
from alembic.config import Config
command.upgrade(Config("alembic.ini"), "head")
from homemon.api.app import app
from homemon.api.config import settings

client = TestClient(app)
assert client.get("/health/ready").status_code == 200
headers = {"Authorization": "Bearer " + settings.admin_token}
inventory = client.get("/v1/devices", headers=headers)
inventory.raise_for_status()
for device in inventory.json():
    if device["latest"]:
        history = client.get(f"/v1/devices/{device['id']}/history?limit=1", headers=headers)
        history.raise_for_status()
        assert history.json()[0] == device["latest"]
print("Restored inventory and latest telemetry verified")
PYTHON
