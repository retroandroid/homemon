#!/usr/bin/env bash
set -euo pipefail

app=${1:?Pass the path to the extracted HomeMon-Agent executable}
work=$(mktemp -d)
xvfb_pid=
cleanup() {
    if [[ -n "$xvfb_pid" ]]; then
        kill "$xvfb_pid" 2>/dev/null || true
        wait "$xvfb_pid" 2>/dev/null || true
    fi
    rm -rf -- "$work"
}
trap cleanup EXIT

Xvfb -displayfd 3 -nolisten tcp -screen 0 1024x768x24 3>"$work/display" &
xvfb_pid=$!
for _ in {1..50}; do
    [[ -s "$work/display" ]] && break
    kill -0 "$xvfb_pid"
    sleep 0.1
done
test -s "$work/display"
DISPLAY=":$(cat "$work/display")" XDG_STATE_HOME="$work" timeout 30 "$app" --self-test
