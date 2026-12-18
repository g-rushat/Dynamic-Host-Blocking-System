#!/usr/bin/env bash
set -e
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT/src/topology"
echo "[START] Mininet topology — keep this terminal open"
exec sudo python3 topology.py
