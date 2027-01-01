#!/bin/bash
set -euo pipefail
cd /home/ubuntu/android/crdroid

echo "=== Build preflight $(date -u +%FT%TZ) ==="
echo "device: $(git -C device/infinix/X663 log -1 --oneline)"
echo "vendor: $(git -C vendor/infinix/X663 log -1 --oneline)"
echo "gapps:  $(git -C vendor/gapps log -1 --oneline)"
nproc --all
free -h
df -h / /home/ubuntu | tail -n +2

export CCACHE_MAXSIZE=50G
source build/envsetup.sh
lunch lineage_X663-eng

echo "=== mka bacon $(date -u +%FT%TZ) ==="
mka bacon -j"$(nproc --all)"
echo "=== Build finished $(date -u +%FT%TZ) ==="
ls -lh out/target/product/X663/*.zip 2>/dev/null || true
