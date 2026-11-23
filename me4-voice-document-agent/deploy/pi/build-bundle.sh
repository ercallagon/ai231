#!/usr/bin/env bash
# Build the Pi client bundle from this checkout: only the files the Pi needs, no data or keys.
#   bash deploy/pi/build-bundle.sh OUT_DIR   ->  OUT_DIR/me4-pi-client-<commit>.tar.gz
set -euo pipefail
out=${1:?usage: build-bundle.sh OUT_DIR}
root=$(cd "$(dirname "$0")/../.." && pwd)
rev=$(git -C "$root" rev-parse --short HEAD 2>/dev/null || echo unversioned)
if [ -n "$(git -C "$root" status --porcelain -- src/me4_voice/pi_client.py deploy/pi requirements-voice.txt 2>/dev/null)" ]; then
  rev="$rev-dirty"
fi
mkdir -p "$out"
bundle="$(cd "$out" && pwd)/me4-pi-client-$rev.tar.gz"
tar -C "$root" --owner=0 --group=0 --numeric-owner -czf "$bundle" \
  src/me4_voice/__init__.py src/me4_voice/pi_client.py requirements-voice.txt \
  deploy/pi/README.md deploy/pi/me4-pi-client.service deploy/pi/pi-client.env.example
echo "$bundle"
