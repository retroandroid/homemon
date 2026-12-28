#!/usr/bin/env bash
set -euo pipefail
umask 077
src=$(pwd)
work=$(mktemp -d)
cd "$work"
export HOMEMON_DIR="$work" HOMEMON_ROLLBACK_DRILL=1 COMPOSE_PROJECT_NAME="hmtest$RANDOM$RANDOM"
export HOMEMON_API_PORT=0 COMPOSE_PROFILES=
unset HOMEMON_IMAGE
cp "$src/compose.yaml" .
cp -r "$src/scripts" .
cp "$src/.env.example" .env
python3 scripts/init_env.py
registry=$(docker run -d --rm -p 127.0.0.1::5000 registry:2.8.3)
cleanup() {
  docker compose down -v
  docker stop "$registry"
  for label in good next broken; do docker image rm "$repo:$label" >/dev/null 2>&1 || true; done
  cd "$src"
  python3 -c 'import shutil,sys; shutil.rmtree(sys.argv[1])' "$work"
}
repo="$(docker port "$registry" 5000/tcp)/homemon"
trap cleanup EXIT
for label in good next broken; do
  {
    echo "FROM ${1:-homemon:local}"
    echo "LABEL drill=$label"
    echo 'HEALTHCHECK --interval=2s --start-period=3s --retries=8 CMD python -c "import urllib.request; urllib.request.urlopen('\''http://127.0.0.1:8000/health/ready'\'')"'
    if [[ $label == broken ]]; then echo 'HEALTHCHECK --interval=1s --start-period=1s --retries=1 CMD exit 1'; fi
  } | docker build --builder default -q -t "$repo:$label" -
  docker push -q "$repo:$label"
  docker inspect --format '{{index .RepoDigests 0}}' "$repo:$label" > "$label"
done
docker compose up -d --wait db
bash scripts/deploy.sh "$(cat good)"
docker compose exec -T -e HOMEMON_URL=http://127.0.0.1:8000 api python - < scripts/remote_smoke.py
bash scripts/deploy.sh "$(cat next)"
bash scripts/rollback.sh
verify() {
  cmp good current-image
  test "$(docker inspect -f '{{.Config.Image}}' "$(docker compose ps -q api)")" = "$(cat good)"
  test "$(docker compose exec -T db psql -U homemon -Atc 'select count(*) from telemetry')" = 1
}
verify
if bash scripts/deploy.sh "$(cat broken)" >failed.log 2>&1; then exit 1; fi
grep -i unhealthy failed.log
verify
echo 'Manual and automatic rollback passed with telemetry retained'
