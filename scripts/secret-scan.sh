#!/usr/bin/env bash
set -euo pipefail
# Hosted Linux amd64 CI only. Immutable binary checksum, no action license/token needed.
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
curl --fail --location --silent --show-error \
  https://github.com/gitleaks/gitleaks/releases/download/v8.24.3/gitleaks_8.24.3_linux_x64.tar.gz \
  -o "$work/gitleaks.tar.gz"
printf '9991e0b2903da4c8f6122b5c3186448b927a5da4deef1fe45271c3793f4ee29c  %s\n' "$work/gitleaks.tar.gz" | sha256sum -c -
tar -xzf "$work/gitleaks.tar.gz" -C "$work" gitleaks
"$work/gitleaks" git --no-banner --redact --exit-code=1
