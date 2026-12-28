#!/usr/bin/env python3
"""Replace /init in a newc ramdisk and add /twrp_redirect.sh.

Preserves every other entry byte-for-byte, including symlink modes, ownership
and timestamps.  Input/output are gzip-compressed newc cpio archives.
"""

import gzip
import os
import stat
import sys

MAGIC = b"070701"
HEADER_SIZE = 110


def align4(n):
    return (n + 3) & ~3


def parse_entries(data):
    entries = []
    off = 0
    while True:
        if off + HEADER_SIZE > len(data):
            raise SystemExit(f"truncated header at {off}")
        hdr = data[off:off + HEADER_SIZE]
        if hdr[:6] != MAGIC:
            raise SystemExit(f"bad magic at {off}: {hdr[:6]!r}")
        fields = [int(hdr[6 + 8 * i:14 + 8 * i], 16) for i in range(13)]
        (ino, mode, uid, gid, nlink, mtime, filesize,
         devmajor, devminor, rdevmajor, rdevminor, namesize, check) = fields
        name_off = off + HEADER_SIZE
        name = data[name_off:name_off + namesize]
        if not name.endswith(b"\0"):
            raise SystemExit(f"unterminated name at {off}")
        name_str = name[:-1].decode()
        data_off = align4(name_off + namesize)
        file_data = data[data_off:data_off + filesize]
        end = align4(data_off + filesize)
        raw = data[off:end]
        entries.append({
            "name": name_str,
            "mode": mode,
            "ino": ino,
            "uid": uid,
            "gid": gid,
            "nlink": nlink,
            "mtime": mtime,
            "filesize": filesize,
            "devmajor": devmajor,
            "devminor": devminor,
            "rdevmajor": rdevmajor,
            "rdevminor": rdevminor,
            "raw": raw,
            "data": file_data,
        })
        if name_str == "TRAILER!!!":
            off = end
            break
        off = end
    trailing = data[off:]
    if trailing.strip(b"\0"):
        raise SystemExit(f"non-zero trailing data after trailer: {len(trailing)} bytes")
    return entries, trailing


def make_entry(name, mode, data, ino, uid=0, gid=0, nlink=1, mtime=0):
    name_bytes = name.encode() + b"\0"
    fields = [ino, mode, uid, gid, nlink, mtime, len(data),
              0, 0, 0, 0, len(name_bytes), 0]
    hdr = MAGIC + b"".join(f"{v:08x}".encode() for v in fields)
    if len(hdr) != HEADER_SIZE:
        raise SystemExit("internal header length error")
    out = hdr + name_bytes
    out += b"\0" * (align4(len(out)) - len(out))
    out += data
    out += b"\0" * (align4(len(out)) - len(out))
    return out


def main():
    if len(sys.argv) != 5:
        raise SystemExit("usage: repack_boot_ramdisk.py <in.ramdisk.gz> <init> <twrp_redirect.sh> <out.ramdisk.gz>")
    in_gz, init_path, script_path, out_gz = sys.argv[1:]
    with gzip.open(in_gz, "rb") as f:
        data = f.read()
    entries, trailing = parse_entries(data)
    with open(init_path, "rb") as f:
        init_data = f.read()
    with open(script_path, "rb") as f:
        script_data = f.read()

    init_seen = 0
    script_present = 0
    max_ino = max(e["ino"] for e in entries)
    out = bytearray()
    for e in entries:
        if e["name"] == "init":
            init_seen += 1
            out += make_entry("init", stat.S_IFREG | 0o755, init_data,
                              e["ino"], mtime=0)
        elif e["name"] == "twrp_redirect.sh":
            script_present += 1
            out += e["raw"]
        elif e["name"] == "TRAILER!!!":
            out += make_entry("twrp_redirect.sh", stat.S_IFREG | 0o755,
                              script_data, max_ino + 1, mtime=0)
            out += e["raw"]
        else:
            out += e["raw"]
    out += trailing
    if init_seen != 1:
        raise SystemExit(f"expected exactly one init entry, found {init_seen}")
    if script_present:
        raise SystemExit("twrp_redirect.sh already present in input ramdisk")

    # Re-parse our output to validate framing before writing.
    parse_entries(bytes(out))
    with open(out_gz, "wb") as raw:
        with gzip.GzipFile(filename="", mode="wb", fileobj=raw,
                           compresslevel=9, mtime=0) as f:
            f.write(out)
    print(f"entries={len(entries)} init_bytes={len(init_data)} "
          f"script_bytes={len(script_data)} ramdisk_gz={os.path.getsize(out_gz)}")


if __name__ == "__main__":
    main()
