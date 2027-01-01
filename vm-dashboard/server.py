#!/usr/bin/env python3
"""X663 Build Dashboard - persistent monitoring and action web UI."""

import argparse
import collections
import json
import os
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402

HOME = os.path.expanduser("~")
ANDROID_DIR = os.path.join(HOME, "android", "crdroid")
DEVICE_DIR = os.path.join(ANDROID_DIR, "device", "infinix", "X663")
VENDOR_DIR = os.path.join(ANDROID_DIR, "vendor", "infinix", "X663")
GAPPS_DIR = os.path.join(ANDROID_DIR, "vendor", "gapps")
PRODUCT_OUT = os.path.join(ANDROID_DIR, "out", "target", "product", "X663")
STATIC_DIR = os.path.join(common.BASE_DIR, "static")
PUBLIC_IP = os.environ.get("X663_PUBLIC_IP", "65.2.59.160")
PUBLIC_PORT = int(os.environ.get("X663_PUBLIC_PORT", "1433"))
CCACHE_TTL = 6.0
GIT_TTL = 10.0
ARTIFACT_TTL = 8.0
TELEMETRY_INTERVAL = 2.0

PRESETS = [
    {
        "id": "build-rom",
        "name": "Build crDroid ROM",
        "kind": "build",
        "description": "Run mka bacon for lineage_X663-eng on the VM reusing the existing ccache.",
        "confirm": "This starts the crDroid 13 build through x663-action. Existing outputs and ccache are reused.",
        "danger": False,
        "script": "build-rom.sh",
    },
    {
        "id": "sync-trees",
        "name": "Sync device trees",
        "kind": "sync",
        "description": "Fetch and fast-forward device, vendor, and GApps trees from origin.",
        "confirm": "Only fast-forward merges run. Uncommitted changes or divergent history abort the sync.",
        "danger": False,
        "script": "sync-trees.sh",
    },
]


def load_ui_token():
    path = os.path.join(common.BASE_DIR, ".ui_token")
    try:
        with open(path, "r") as f:
            tok = f.read().strip()
        if len(tok) >= 24:
            return tok
    except OSError:
        pass
    tok = secrets.token_urlsafe(32)
    try:
        with open(path, "w") as f:
            f.write(tok + "\n")
        os.chmod(path, 0o600)
    except OSError:
        pass
    return tok


UI_TOKEN = load_ui_token()

_cache_lock = threading.Lock()
_cache = {
    "ccache_at": 0.0,
    "ccache": None,
    "git_at": 0.0,
    "git": None,
    "artifacts_at": 0.0,
    "artifacts": None,
    "kernel_at": 0.0,
    "kernel": None,
}
_cpu_prev = None
_cpu_prev_lock = threading.Lock()
_net_prev = None
_net_prev_lock = threading.Lock()
_disk_io_prev = None
_disk_io_prev_lock = threading.Lock()
_sample_lock = threading.Lock()
_telemetry_lock = threading.Lock()
_telemetry = {"latest": None, "history": collections.deque(maxlen=180)}
DISK_RE = re.compile(r"^(sd[a-z]+|vd[a-z]+|xvd[a-z]+|nvme\d+n\d+|mmcblk\d+)$")


def read_text(path, default=""):
    try:
        with open(path, "r", errors="replace") as f:
            return f.read()
    except OSError:
        return default


def run_cmd(args, timeout=5.0):
    try:
        p = subprocess.run(
            args,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            timeout=timeout,
            text=True,
            errors="replace",
        )
        return p.returncode, p.stdout or ""
    except Exception as exc:
        return 127, str(exc)


def parse_iso_epoch(value):
    if not value:
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()
    except Exception:
        return None


def cpu_stats():
    global _cpu_prev
    raw = read_text("/proc/stat")
    cores = []
    for line in raw.splitlines():
        if not re.match(r"^cpu\d+\s", line):
            continue
        parts = line.split()
        name = parts[0]
        vals = [int(x) for x in parts[1:]]
        if len(vals) < 8:
            continue
        idle = vals[3] + vals[4]
        total = sum(vals[:8])
        cores.append({"name": name, "idle": idle, "total": total})
    with _cpu_prev_lock:
        prev = _cpu_prev
        out_cores = []
        total_delta = 0
        idle_delta = 0
        for core in cores:
            p = (prev or {}).get(core["name"])
            if p:
                dt = core["total"] - p["total"]
                di = core["idle"] - p["idle"]
                usage = max(0.0, min(100.0, (1.0 - di / dt) * 100.0)) if dt > 0 else 0.0
            else:
                dt = core["total"]
                di = core["idle"]
                usage = max(0.0, min(100.0, (1.0 - di / dt) * 100.0)) if dt > 0 else 0.0
            if p:
                total_delta += max(0, core["total"] - p["total"])
                idle_delta += max(0, core["idle"] - p["idle"])
            out_cores.append({"name": core["name"], "usage": round(usage, 1)})
        if prev is not None and total_delta > 0:
            overall = (1.0 - idle_delta / total_delta) * 100.0
        else:
            total_sum = sum(c["total"] for c in cores)
            idle_sum = sum(c["idle"] for c in cores)
            overall = (1.0 - idle_sum / total_sum) * 100.0 if total_sum else 0.0
        _cpu_prev = {c["name"]: {"total": c["total"], "idle": c["idle"]} for c in cores}
        return round(max(0.0, min(100.0, overall)), 1), out_cores


def model_name():
    raw = read_text("/proc/cpuinfo")
    for line in raw.splitlines():
        if line.lower().startswith("model name"):
            return line.split(":", 1)[1].strip()
    return ""


def mem_stats():
    raw = read_text("/proc/meminfo")
    data = {}
    for line in raw.splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            m = re.search(r"(\d+)", v)
            if m:
                data[k.strip()] = int(m.group(1)) * 1024
    total = data.get("MemTotal", 0)
    avail = data.get("MemAvailable", data.get("MemFree", 0))
    swap_total = data.get("SwapTotal", 0)
    swap_free = data.get("SwapFree", 0)
    used = max(0, total - avail)
    return {
        "total": total,
        "used": used,
        "available": avail,
        "free": data.get("MemFree", 0),
        "buffers": data.get("Buffers", 0),
        "cached": data.get("Cached", 0) + data.get("SReclaimable", 0),
        "percent": round(used * 100.0 / total, 1) if total else 0.0,
        "swap_total": swap_total,
        "swap_used": max(0, swap_total - swap_free),
        "swap_percent": round((swap_total - swap_free) * 100.0 / swap_total, 1) if swap_total else 0.0,
    }


def disk_stats():
    result = {}
    for label, path in (("root", "/"), ("home", HOME)):
        try:
            u = shutil.disk_usage(path)
            result[label] = {
                "path": path,
                "total": u.total,
                "used": u.used,
                "free": u.free,
                "percent": round(u.used * 100.0 / u.total, 1) if u.total else 0.0,
            }
        except OSError as exc:
            result[label] = {"path": path, "error": str(exc)}
    return result


def net_stats():
    global _net_prev
    raw = read_text("/proc/net/dev")
    now = time.time()
    current = {}
    rx_total = 0
    tx_total = 0
    for line in raw.splitlines()[2:]:
        if ":" not in line:
            continue
        iface, data = line.split(":", 1)
        iface = iface.strip()
        if iface == "lo":
            continue
        parts = data.split()
        if len(parts) < 16:
            continue
        try:
            rx = int(parts[0])
            tx = int(parts[8])
        except ValueError:
            continue
        current[iface] = (rx, tx)
        rx_total += rx
        tx_total += tx
    with _net_prev_lock:
        prev = _net_prev
        _net_prev = {"t": now, "ifs": current, "rx": rx_total, "tx": tx_total}
    dt = now - prev["t"] if prev else 0.0
    rx_rate = max(0.0, (rx_total - prev["rx"]) / dt) if prev and dt > 0 else 0.0
    tx_rate = max(0.0, (tx_total - prev["tx"]) / dt) if prev and dt > 0 else 0.0
    interfaces = []
    for iface, (rx, tx) in sorted(current.items()):
        if prev and dt > 0 and iface in prev["ifs"]:
            prx, ptx = prev["ifs"][iface]
            irx = max(0.0, (rx - prx) / dt)
            itx = max(0.0, (tx - ptx) / dt)
        else:
            irx = itx = 0.0
        interfaces.append(
            {
                "name": iface,
                "rx_rate": round(irx, 1),
                "tx_rate": round(itx, 1),
                "rx_total": rx,
                "tx_total": tx,
            }
        )
    return {
        "rx_rate": round(rx_rate, 1),
        "tx_rate": round(tx_rate, 1),
        "rx_total": rx_total,
        "tx_total": tx_total,
        "interfaces": interfaces,
    }


def disk_io_stats():
    global _disk_io_prev
    raw = read_text("/proc/diskstats")
    now = time.time()
    read_bytes = 0
    write_bytes = 0
    for line in raw.splitlines():
        parts = line.split()
        if len(parts) < 10 or not DISK_RE.match(parts[2]):
            continue
        try:
            read_bytes += int(parts[5]) * 512
            write_bytes += int(parts[9]) * 512
        except ValueError:
            continue
    with _disk_io_prev_lock:
        prev = _disk_io_prev
        _disk_io_prev = {"t": now, "read": read_bytes, "write": write_bytes}
    if prev and now > prev["t"]:
        dt = now - prev["t"]
        rr = max(0.0, (read_bytes - prev["read"]) / dt)
        wr = max(0.0, (write_bytes - prev["write"]) / dt)
    else:
        rr = wr = 0.0
    return {
        "read_rate": round(rr, 1),
        "write_rate": round(wr, 1),
        "read_total": read_bytes,
        "write_total": write_bytes,
    }


def load_stats():
    parts = read_text("/proc/loadavg").split()
    load = [0.0, 0.0, 0.0]
    running = total = None
    if len(parts) >= 4:
        try:
            load = [round(float(parts[0]), 2), round(float(parts[1]), 2), round(float(parts[2]), 2)]
        except ValueError:
            pass
        m = re.match(r"(\d+)/(\d+)", parts[3])
        if m:
            running, total = int(m.group(1)), int(m.group(2))
    return load, running, total


def uptime_seconds():
    try:
        return round(float(read_text("/proc/uptime").split()[0]), 1)
    except Exception:
        return None


def process_list(limit=10):
    rc, out = run_cmd(
        ["ps", "-eo", "pid,user,pcpu,pmem,rss,stat,etime,args", "--sort=-pcpu", "--no-headers"],
        timeout=3.0,
    )
    if rc != 0:
        return []
    items = []
    for line in out.splitlines():
        parts = line.strip().split(None, 7)
        if len(parts) < 8:
            continue
        pid, user, pcpu, pmem, rss, statv, etime, args = parts
        if args.startswith("ps -eo"):
            continue
        try:
            rss_kb = int(rss)
            cpu_f = float(pcpu)
            mem_f = float(pmem)
        except ValueError:
            continue
        items.append(
            {
                "pid": pid,
                "user": user,
                "cpu": round(cpu_f, 1),
                "mem": round(mem_f, 1),
                "rss_kb": rss_kb,
                "stat": statv,
                "etime": etime,
                "command": args[:260],
            }
        )
        if len(items) >= limit:
            break
    return items


def parse_ccache(text):
    info = {}
    for line in text.splitlines():
        s = line.strip()
        m = re.match(r"Hits:\s+(\d+)\s*/\s*(\d+)\s*\(([\d.]+)\s*%\)", s)
        if m:
            info["hits"] = int(m.group(1))
            info["hit_attempts"] = int(m.group(2))
            info["hit_rate"] = float(m.group(3))
            continue
        m = re.match(r"Misses:\s+(\d+)", s)
        if m:
            info["misses"] = int(m.group(1))
            continue
        m = re.match(r"Direct:\s+(\d+)\s*/\s*(\d+)", s)
        if m:
            info["direct_hits"] = int(m.group(1))
            info["direct_attempts"] = int(m.group(2))
            continue
        m = re.match(r"Preprocessed:\s+(\d+)\s*/\s*(\d+)\s*\(([\d.]+)\s*%\)", s)
        if m:
            info["preprocessed_hits"] = int(m.group(1))
            info["preprocessed_attempts"] = int(m.group(2))
            info["preprocessed_rate"] = float(m.group(3))
            continue
        m = re.match(r"Cache size \(GB\):\s*([\d.]+)\s*/\s*([\d.]+)", s)
        if m:
            info["cache_size_gb"] = float(m.group(1))
            info["max_size_gb"] = float(m.group(2))
            info["percent"] = round(float(m.group(1)) * 100.0 / float(m.group(2)), 2) if float(m.group(2)) else 0.0
    return info


def ccache_stats():
    now = time.time()
    with _cache_lock:
        if _cache["ccache"] is not None and now - _cache["ccache_at"] < CCACHE_TTL:
            return _cache["ccache"]
    rc, out = run_cmd(["ccache", "-s"], timeout=4.0)
    info = parse_ccache(out) if rc == 0 else {"error": out.strip() or "ccache -s failed"}
    info["config"] = read_text(os.path.join(HOME, ".ccache", "ccache.conf")).strip()
    with _cache_lock:
        _cache["ccache"] = info
        _cache["ccache_at"] = now
    return info


def git_info():
    now = time.time()
    with _cache_lock:
        if _cache["git"] is not None and now - _cache["git_at"] < GIT_TTL:
            return _cache["git"]
    result = {}
    for name, path in (("device", DEVICE_DIR), ("vendor", VENDOR_DIR), ("gapps", GAPPS_DIR)):
        if not os.path.isdir(path):
            result[name] = {"present": False}
            continue
        if not os.path.exists(os.path.join(path, ".git")):
            result[name] = {"present": True, "repo": False}
            continue
        rc1, branch = run_cmd(["git", "-C", path, "rev-parse", "--abbrev-ref", "HEAD"], timeout=3)
        rc2, log = run_cmd(["git", "-C", path, "log", "-1", "--format=%h %s"], timeout=3)
        rc3, status = run_cmd(["git", "-C", path, "status", "--porcelain"], timeout=4)
        result[name] = {
            "present": True,
            "repo": True,
            "branch": branch.strip() if rc1 == 0 else "",
            "commit": log.strip() if rc2 == 0 else "",
            "dirty": bool(status.strip()) if rc3 == 0 else None,
            "dirty_count": len([x for x in status.splitlines() if x.strip()]) if rc3 == 0 else None,
        }
    with _cache_lock:
        _cache["git"] = result
        _cache["git_at"] = now
    return result


def artifact_list():
    now = time.time()
    with _cache_lock:
        if _cache["artifacts"] is not None and now - _cache["artifacts_at"] < ARTIFACT_TTL:
            return _cache["artifacts"]
    items = []
    if os.path.isdir(PRODUCT_OUT):
        try:
            for entry in os.scandir(PRODUCT_OUT):
                if entry.is_file() and (entry.name.endswith(".zip") or entry.name.endswith(".img")):
                    st = entry.stat()
                    items.append(
                        {
                            "name": entry.name,
                            "size": st.st_size,
                            "mtime": datetime.fromtimestamp(st.st_mtime, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                            "mtime_epoch": st.st_mtime,
                        }
                    )
        except OSError:
            pass
    items.sort(key=lambda x: x["mtime_epoch"], reverse=True)
    items = items[:20]
    for item in items:
        item.pop("mtime_epoch", None)
    with _cache_lock:
        _cache["artifacts"] = items
        _cache["artifacts_at"] = now
    return items


def kernel_release():
    now = time.time()
    with _cache_lock:
        if _cache["kernel"] is not None and now - _cache["kernel_at"] < 60.0:
            return _cache["kernel"]
    rc, out = run_cmd(["uname", "-r"], timeout=2)
    value = out.strip() if rc == 0 else ""
    with _cache_lock:
        _cache["kernel"] = value
        _cache["kernel_at"] = now
    return value


def collect_telemetry_sample():
    with _sample_lock:
        cpu_pct, cores = cpu_stats()
        mem = mem_stats()
        net = net_stats()
        io = disk_io_stats()
        load, running, total = load_stats()
        procs = process_list(10)
        up = uptime_seconds()
        sample = {
            "at": common.iso_now(),
            "t": round(time.time(), 1),
            "cpu_pct": cpu_pct,
            "cores": cores,
            "memory": mem,
            "network": net,
            "disk_io": io,
            "loadavg": load,
            "tasks_running": running,
            "tasks_total": total,
            "processes": procs,
            "uptime_sec": up,
        }
        point = {
            "t": sample["t"],
            "cpu": cpu_pct,
            "mem": mem["percent"],
            "rx": net["rx_rate"],
            "tx": net["tx_rate"],
            "load": load[0] if load else 0.0,
        }
        with _telemetry_lock:
            _telemetry["latest"] = sample
            _telemetry["history"].append(point)
        return sample


def telemetry_loop():
    while True:
        try:
            collect_telemetry_sample()
        except Exception:
            pass
        time.sleep(TELEMETRY_INTERVAL)


def telemetry_snapshot():
    with _telemetry_lock:
        latest = _telemetry["latest"]
        history = list(_telemetry["history"])
    if latest is None:
        collect_telemetry_sample()
        with _telemetry_lock:
            latest = _telemetry["latest"]
            history = list(_telemetry["history"])
    return latest, history


PROGRESS_PCT = re.compile(r"\[\s*(\d+)%\s+(\d+)/(\d+)\s*\]\s*(.*)")
PROGRESS_NUM = re.compile(r"\[\s*(\d+)/(\d+)\s*\]\s*(.*)")
REPO_PCT = re.compile(r"(Receiving objects|Resolving deltas|Counting objects|Compressing objects):\s*(\d+)%")


def read_log_tail(path, max_bytes=262144):
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            if size > max_bytes:
                f.seek(size - max_bytes)
                data = f.read()
                if b"\n" in data:
                    data = data.split(b"\n", 1)[1]
            else:
                data = f.read()
        return data.decode("utf-8", "replace")
    except OSError:
        return ""


def action_progress(action, tail_lines=160):
    log_path = os.path.join(common.LOG_DIR, action.get("log_file", ""))
    text = read_log_tail(log_path)
    lines = [ln.rstrip("\r") for ln in text.splitlines()]
    nonempty = [ln for ln in lines if ln.strip()]
    last_line = nonempty[-1] if nonempty else ""
    progress = None
    for ln in reversed(lines):
        m = PROGRESS_PCT.search(ln)
        if m:
            progress = {
                "percent": int(m.group(1)),
                "current": int(m.group(2)),
                "total": int(m.group(3)),
                "text": m.group(4).strip(),
            }
            break
        m = PROGRESS_NUM.search(ln)
        if m:
            cur, total = int(m.group(1)), int(m.group(2))
            pct = int(cur * 100 / total) if total else 0
            progress = {"percent": pct, "current": cur, "total": total, "text": m.group(3).strip()}
            break
    if progress is None:
        for ln in reversed(lines[-40:]):
            m = REPO_PCT.search(ln)
            if m:
                progress = {"percent": int(m.group(2)), "text": ln.strip(), "indeterminate": False}
                break
    try:
        log_size = os.path.getsize(log_path)
    except OSError:
        log_size = 0
    return {
        "progress": progress,
        "last_line": last_line[:500],
        "tail": lines[-tail_lines:] if tail_lines else [],
        "log_size": log_size,
    }


def preset_command(preset):
    return ["bash", os.path.join(common.BASE_DIR, "scripts", preset["script"])]


def preset_public_list():
    out = []
    for preset in PRESETS:
        item = {k: preset[k] for k in ("id", "name", "kind", "description", "confirm", "danger")}
        item["available"] = os.path.isfile(preset_command(preset)[1])
        out.append(item)
    return out


def find_running(state):
    for action in state.get("actions", []):
        if action.get("status") == "running":
            return action
    return None


def state_payload():
    state = common.load_state_repair()
    actions = state.get("actions", [])
    current = find_running(state)
    now_epoch = time.time()
    current_detail = None
    if current is not None:
        detail = action_progress(current, 160)
        started = parse_iso_epoch(current.get("started_at"))
        elapsed = round(now_epoch - started, 1) if started else None
        current_detail = {"action": current, "elapsed_sec": elapsed, **detail}
    recent = []
    for action in actions[:40]:
        item = dict(action)
        if item.get("status") == "running":
            detail = action_progress(item, 160)
            item["progress"] = detail["progress"]
            item["last_line"] = detail["last_line"]
            item["log_size"] = detail["log_size"]
        else:
            log_path = os.path.join(common.LOG_DIR, item.get("log_file", ""))
            try:
                item["log_size"] = os.path.getsize(log_path)
            except OSError:
                item["log_size"] = 0
        recent.append(item)
    last_detail = None
    if current is None and recent:
        last = dict(recent[0])
        detail = action_progress(last, 120)
        last["progress"] = detail["progress"]
        last["last_line"] = detail["last_line"]
        last["tail"] = detail["tail"]
        last["log_size"] = detail["log_size"]
        last_detail = last
    latest, history = telemetry_snapshot()
    host = socket.gethostname()
    return {
        "generated_at": common.iso_now(),
        "server": {
            "hostname": host,
            "public_url": f"http://{PUBLIC_IP}:{PUBLIC_PORT}/",
            "dashboard_dir": common.BASE_DIR,
            "service": "x663-dashboard.service",
            "uptime_sec": latest.get("uptime_sec"),
            "loadavg": latest.get("loadavg", []),
            "tasks_running": latest.get("tasks_running"),
            "tasks_total": latest.get("tasks_total"),
            "cpu_model": model_name(),
            "cpu_count": os.cpu_count(),
            "kernel": kernel_release(),
        },
        "stats": {
            "cpu": {"percent": latest["cpu_pct"], "cores": latest["cores"]},
            "memory": latest["memory"],
            "network": latest["network"],
            "disk": disk_stats(),
            "disk_io": latest["disk_io"],
            "ccache": ccache_stats(),
            "processes": latest["processes"],
        },
        "history": history,
        "current": current_detail,
        "last_action": last_detail,
        "actions": recent,
        "git": git_info(),
        "artifacts": artifact_list(),
        "presets": preset_public_list(),
    }


def launch_preset(preset_id):
    preset = next((p for p in PRESETS if p["id"] == preset_id), None)
    if preset is None:
        return 404, {"ok": False, "error": "unknown preset"}
    script = preset_command(preset)[1]
    if not os.path.isfile(script):
        return 400, {"ok": False, "error": f"preset script missing: {os.path.basename(script)}"}
    state = common.load_state_repair()
    running = find_running(state)
    if running:
        return 409, {"ok": False, "error": f"action #{running.get('id')} is already running"}
    action_bin = os.path.join(common.BASE_DIR, "x663-action")
    if not os.path.isfile(action_bin):
        return 500, {"ok": False, "error": "x663-action wrapper not found"}
    try:
        proc = subprocess.Popen(
            [
                action_bin,
                "--kind",
                preset["kind"],
                "--name",
                preset["name"],
                "--meta",
                f"preset={preset['id']}",
                "--",
                *preset_command(preset),
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            cwd=common.BASE_DIR,
            close_fds=True,
        )
    except OSError as exc:
        return 500, {"ok": False, "error": str(exc)}
    found = None
    deadline = time.time() + 0.8
    while time.time() < deadline:
        st = common.load_state_repair()
        for action in st.get("actions", []):
            if str(action.get("pid")) == str(proc.pid):
                found = action
                break
        if found:
            break
        rc = proc.poll()
        if rc is not None:
            if rc == 75:
                return 409, {"ok": False, "error": "another action is already running"}
            time.sleep(0.1)
            st = common.load_state_repair()
            for action in st.get("actions", []):
                if str(action.get("pid")) == str(proc.pid):
                    found = action
                    break
            break
        time.sleep(0.05)
    if found is None:
        return 202, {"ok": True, "message": "action launched", "pid": proc.pid}
    return 200, {"ok": True, "action": found}


def mark_stopped(action_id):
    def apply(state):
        for action in state.get("actions", []):
            if str(action.get("id")) != str(action_id):
                continue
            if action.get("status") == "running":
                action["status"] = "interrupted"
                action["exit_code"] = action.get("exit_code") or 143
                action["ended_at"] = action.get("ended_at") or common.iso_now()
                started = parse_iso_epoch(action.get("started_at"))
                if started and action.get("duration_sec") is None:
                    action["duration_sec"] = round(time.time() - started, 2)
            elif action.get("status") == "interrupted" and action.get("exit_code") is None:
                action["exit_code"] = 143
                if action.get("duration_sec") is None:
                    started = parse_iso_epoch(action.get("started_at"))
                    if started:
                        action["duration_sec"] = round(time.time() - started, 2)
            return action
        return None

    return common.update_state(apply)


def stop_running_action():
    state = common.load_state_repair()
    running = find_running(state)
    if running is None:
        return 409, {"ok": False, "error": "no action is running"}
    action_id = running.get("id")
    pid = running.get("pid")
    child = running.get("child_pid")
    if pid and common.pid_alive(pid):
        try:
            os.kill(int(pid), signal.SIGTERM)
        except OSError:
            pass
    deadline = time.time() + 2.5
    final = None
    while time.time() < deadline:
        st = common.load_state_repair()
        final = next((a for a in st.get("actions", []) if str(a.get("id")) == str(action_id)), None)
        if final and final.get("status") != "running":
            break
        time.sleep(0.1)
    if not final or final.get("status") == "running":
        targets = []
        if child:
            targets.append(int(child))
        if pid:
            targets.append(int(pid))
        for target in targets:
            if not common.pid_alive(target):
                continue
            try:
                pgid = os.getpgid(target)
                if pgid == target:
                    os.killpg(pgid, signal.SIGTERM)
                else:
                    os.kill(target, signal.SIGTERM)
            except OSError:
                pass
        time.sleep(0.4)
        for target in targets:
            if common.pid_alive(target):
                try:
                    os.kill(target, signal.SIGKILL)
                except OSError:
                    pass
        final = mark_stopped(action_id)
    elif final.get("status") == "interrupted" and final.get("exit_code") is None:
        final = mark_stopped(action_id)
    if child and common.pid_alive(child):
        try:
            pgid = os.getpgid(int(child))
            if pgid == int(child):
                os.killpg(pgid, signal.SIGKILL)
            else:
                os.kill(int(child), signal.SIGKILL)
        except OSError:
            pass
    return 200, {"ok": True, "action": final or {"id": action_id, "status": "interrupted"}}


def clear_caches():
    with _cache_lock:
        _cache["ccache_at"] = 0.0
        _cache["git_at"] = 0.0
        _cache["artifacts_at"] = 0.0
        _cache["kernel_at"] = 0.0


class Handler(BaseHTTPRequestHandler):
    server_version = "X663Dashboard/2.0"

    def log_message(self, fmt, *args):
        return

    def send_bytes(self, code, data, content_type):
        try:
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def send_json(self, obj, code=200):
        self.send_bytes(code, json.dumps(obj).encode("utf-8"), "application/json; charset=utf-8")

    def send_file(self, path, content_type, download_name=None):
        try:
            size = os.path.getsize(path)
            f = open(path, "rb")
        except OSError:
            self.send_bytes(404, b"not found\n", "text/plain; charset=utf-8")
            return
        try:
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(size))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            if download_name:
                self.send_header("Content-Disposition", f'attachment; filename="{download_name}"')
            self.end_headers()
            while True:
                chunk = f.read(262144)
                if not chunk:
                    break
                try:
                    self.wfile.write(chunk)
                except (BrokenPipeError, ConnectionResetError):
                    break
        finally:
            f.close()

    def read_json_body(self):
        try:
            length = int(self.headers.get("Content-Length", "0") or 0)
        except ValueError:
            return None
        if length < 0 or length > 65536:
            return None
        raw = self.rfile.read(length) if length > 0 else b"{}"
        try:
            data = json.loads(raw.decode("utf-8") or "{}")
        except Exception:
            return None
        return data if isinstance(data, dict) else None

    def render_index(self):
        html = read_text(os.path.join(STATIC_DIR, "index.html"), "")
        return html.replace("__UI_TOKEN__", UI_TOKEN)

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        if path in ("/", "/index.html"):
            html = self.render_index()
            if not html:
                self.send_bytes(500, b"dashboard UI missing\n", "text/plain; charset=utf-8")
                return
            self.send_bytes(200, html.encode("utf-8"), "text/html; charset=utf-8")
            return
        if path == "/static/app.js":
            self.send_file(os.path.join(STATIC_DIR, "app.js"), "application/javascript; charset=utf-8")
            return
        if path == "/static/style.css":
            self.send_file(os.path.join(STATIC_DIR, "style.css"), "text/css; charset=utf-8")
            return
        if path == "/favicon.ico":
            self.send_bytes(204, b"", "image/x-icon")
            return
        if path == "/api/health":
            self.send_json({"ok": True, "time": common.iso_now()})
            return
        if path == "/api/status":
            try:
                self.send_json(state_payload())
            except Exception as exc:
                self.send_json({"error": str(exc)}, code=500)
            return
        m = re.match(r"^/api/log/([0-9]+)$", path)
        if m:
            action_id = m.group(1)
            qs = parse_qs(parsed.query)
            state = common.load_state_repair()
            action = next((a for a in state.get("actions", []) if str(a.get("id")) == action_id), None)
            if action is None:
                self.send_bytes(404, b"action not found\n", "text/plain; charset=utf-8")
                return
            log_path = os.path.join(common.LOG_DIR, os.path.basename(action.get("log_file", "")))
            if qs.get("download", ["0"])[0] in ("1", "true", "yes"):
                self.send_file(log_path, "text/plain; charset=utf-8", f"X663-action-{action_id}.log")
                return
            try:
                tail = max(1, min(20000, int(qs.get("tail", ["1000"])[0])))
            except ValueError:
                tail = 1000
            text = read_log_tail(log_path, max_bytes=1024 * 1024)
            lines = text.splitlines()
            if len(lines) > tail:
                lines = lines[-tail:]
            self.send_bytes(200, ("\n".join(lines) + "\n").encode("utf-8", "replace"), "text/plain; charset=utf-8")
            return
        if path.startswith("/api/download/artifact/"):
            name = unquote(path[len("/api/download/artifact/"):])
            if not name or name != os.path.basename(name) or name.startswith(".") or not name.endswith((".zip", ".img")):
                self.send_bytes(400, b"invalid artifact name\n", "text/plain; charset=utf-8")
                return
            full = os.path.join(PRODUCT_OUT, name)
            if not os.path.isfile(full):
                self.send_bytes(404, b"artifact not found\n", "text/plain; charset=utf-8")
                return
            ctype = "application/zip" if name.endswith(".zip") else "application/octet-stream"
            self.send_file(full, ctype, name)
            return
        self.send_bytes(404, b"not found\n", "text/plain; charset=utf-8")

    def do_POST(self):
        token = self.headers.get("X-X663-Token", "")
        if not token or not secrets.compare_digest(token, UI_TOKEN):
            self.send_json({"ok": False, "error": "invalid dashboard token; reload the page"}, code=403)
            return
        parsed = urlparse(self.path)
        path = parsed.path
        body = self.read_json_body()
        if body is None:
            self.send_json({"ok": False, "error": "invalid JSON body"}, code=400)
            return
        try:
            if path == "/api/action/run":
                preset_id = str(body.get("preset", ""))
                code, payload = launch_preset(preset_id)
                self.send_json(payload, code=code)
                return
            if path == "/api/action/stop":
                code, payload = stop_running_action()
                self.send_json(payload, code=code)
                return
            if path == "/api/refresh":
                clear_caches()
                collect_telemetry_sample()
                self.send_json({"ok": True, "time": common.iso_now()})
                return
            self.send_json({"ok": False, "error": "unknown endpoint"}, code=404)
        except Exception as exc:
            self.send_json({"ok": False, "error": str(exc)}, code=500)


class Server(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


def main():
    global PUBLIC_PORT
    parser = argparse.ArgumentParser(description="X663 build dashboard server")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=PUBLIC_PORT)
    args = parser.parse_args()
    PUBLIC_PORT = args.port
    common.load_state_repair()
    worker = threading.Thread(target=telemetry_loop, name="telemetry", daemon=True)
    worker.start()
    server = Server((args.host, args.port), Handler)
    print(f"X663 dashboard listening on http://{args.host}:{args.port}/", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
