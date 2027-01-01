#!/bin/bash
set -euo pipefail
cd /home/ubuntu/android/crdroid

sync_one() {
    local path="$1" branch="$2"
    echo "=== $path ($branch) ==="
    if [ ! -d "$path/.git" ]; then
        echo "missing git checkout: $path"
        return 1
    fi
    local current
    current="$(git -C "$path" rev-parse --abbrev-ref HEAD)"
    if [ "$current" != "$branch" ]; then
        echo "expected branch $branch but found $current"
        return 1
    fi
    git -C "$path" fetch origin "$branch"
    git -C "$path" merge --ff-only FETCH_HEAD
    git -C "$path" log -1 --oneline
}

sync_one device/infinix/X663 crdroid-13
sync_one vendor/infinix/X663 crdroid-13
sync_one vendor/gapps arm64-13
echo "=== Trees synced $(date -u +%FT%TZ) ==="
