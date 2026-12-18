#!/usr/bin/env bash
set -e
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT/src/detector"
echo "[START] TCP connection detector"
exec python3 server.py "$@"
