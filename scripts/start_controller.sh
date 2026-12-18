#!/usr/bin/env bash
set -e
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT/src/controller"
echo "[START] OS-Ken controller / OpenFlow 1.3 / REST :8080"
exec sudo python3 -c "from os_ken.base.app_manager import AppManager; AppManager.run_apps(['controller_osken'])"
