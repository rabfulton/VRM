#!/usr/bin/env bash
# Run without a checkout or build dependencies to catch undeclared runtime requirements.
set -euo pipefail
source /etc/os-release
case "$ID" in
    debian|ubuntu)
        export DEBIAN_FRONTEND=noninteractive
        apt-get update
        apt-get install -y --no-install-recommends /dist/*.deb fonts-dejavu-core
        ;;
    fedora) dnf -y install /dist/*.rpm dejavu-sans-fonts ;;
    arch)
        pacman -Syu --needed --noconfirm ttf-dejavu
        pacman -U --noconfirm /dist/*.pkg.tar.zst
        ;;
    *) exit 1 ;;
esac
cd /tmp
export QT_QPA_PLATFORM=offscreen QT_QPA_PLATFORMTHEME=basic QT_QUICK_BACKEND=software
domovushka --check
domovushka-mcp --help
python3 - <<'PY'
from pathlib import Path
from vrm_overlay.avatar_catalog import starter_avatars
from vrm_overlay.paths import renderer_executable
import subprocess

assert {Path(entry['path']).name for entry in starter_avatars()} == {'anime.vrm', 'vespa.vrm', 'fox.glb'}
libraries = subprocess.check_output(['ldd', renderer_executable()], text=True)
assert 'not found' not in libraries, libraries
PY
