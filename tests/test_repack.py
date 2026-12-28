#!/usr/bin/env python3
"""Smoke test tools/repack_boot_ramdisk.py on a synthetic newc ramdisk."""

import gzip
import importlib.util
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools" / "repack_boot_ramdisk.py"

spec = importlib.util.spec_from_file_location("repack_boot_ramdisk", TOOL)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


def make_ramdisk():
    entries = []
    entries.append(mod.make_entry("init", stat.S_IFREG | 0o755, b"old-init", 1))
    entries.append(
        mod.make_entry(
            "system/bin/keep", stat.S_IFREG | 0o755, b"keep-me", 2
        )
    )
    entries.append(mod.make_entry("TRAILER!!!", 0, b"", 3))
    return b"".join(entries)


def main():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        in_gz = tmp / "in.gz"
        out_gz = tmp / "out.gz"
        init = tmp / "init"
        script = tmp / "twrp_redirect.sh"
        init.write_bytes(b"new-init-binary")
        script.write_bytes(b"#!/system/bin/sh\necho test\n")
        with gzip.open(in_gz, "wb") as f:
            f.write(make_ramdisk())
        subprocess.run(
            [sys.executable, str(TOOL), str(in_gz), str(init), str(script), str(out_gz)],
            check=True,
        )
        with gzip.open(out_gz, "rb") as f:
            entries, trailing = mod.parse_entries(f.read())
        by_name = {e["name"]: e for e in entries}
        assert by_name["init"]["data"] == b"new-init-binary"
        assert by_name["init"]["mode"] == (stat.S_IFREG | 0o755)
        assert by_name["system/bin/keep"]["data"] == b"keep-me"
        assert by_name["twrp_redirect.sh"]["data"] == b"#!/system/bin/sh\necho test\n"
        assert by_name["twrp_redirect.sh"]["mode"] == (stat.S_IFREG | 0o755)
        assert "TRAILER!!!" in by_name
        assert not trailing.strip(b"\0")
        print("repack smoke test passed")


if __name__ == "__main__":
    main()
