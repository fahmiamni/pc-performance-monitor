import argparse
import os
import re
import socket
import time
import uuid

import psutil
import requests

SENSOR_TYPES = {"Temperature", "Fan", "Power"}
ID_PREFIX_MAP = [
    ("/intelcpu", "CPU"),
    ("/gpu-nvidia", "GPU"),
    ("/gpu-amd", "GPU AMD"),
    ("/gpu-intel", "iGPU"),
    ("/gpu-gtt", "iGPU"),
    ("/nvme", "NVMe"),
    ("/hdd", "HDD"),
    ("/ssd", "SSD"),
    ("/motherboard", "Board"),
    ("/lpc", "Board"),
    ("/ram", "RAM"),
    ("/vram", "RAM"),
    ("/battery", "Battery"),
]


def parse_numeric(raw):
    if raw is None:
        return None
    m = re.search(r"-?\d+(\.\d+)?", str(raw))
    return float(m.group()) if m else None


def display_name(sensor_id, text, hw_label):
    text = (text or "sensor").strip()
    prefix = next((label for p, label in ID_PREFIX_MAP if sensor_id.startswith(p)), None)
    if prefix and not text.lower().startswith(prefix.lower()):
        return f"{prefix} {text}"
    if prefix:
        return text
    if hw_label:
        return f"{hw_label[:24]} {text}"
    return text[:40]


def poll_lhm(url):
    """Returns (temps, fans, powers) dicts or (None, None, None) when unreachable."""
    try:
        resp = requests.get(url.rstrip("/") + "/data.json", timeout=2)
        resp.raise_for_status()
        root = resp.json()
    except Exception:
        return None, None, None

    temps, fans, powers = {}, {}, {}
    seen = {"Temperature": set(), "Fan": set(), "Power": set()}

    def walk(node, hw_label):
        if node.get("HardwareId"):
            hw_label = node.get("Text") or hw_label
        sid = node.get("SensorId")
        if sid:
            stype = node.get("Type")
            if stype in SENSOR_TYPES:
                value = parse_numeric(node.get("RawValue"))
                if value is not None:
                    name = display_name(sid, node.get("Text") or "sensor", hw_label)
                    if name in seen[stype]:
                        name = f"{name} ({sid.rsplit('/', 1)[-1]})"
                    seen[stype].add(name)
                    target = {"Temperature": temps, "Fan": fans, "Power": powers}[stype]
                    target[name] = round(value, 1)
            return
        for child in node.get("Children") or []:
            walk(child, hw_label)

    for child in root.get("Children") or []:
        walk(child, None)
    return temps or None, fans or None, powers or None


def pick_temp(temps, candidates):
    if not temps:
        return None
    for c in candidates:
        if c in temps:
            return temps[c]
    return next((v for k, v in temps.items() if k.startswith(("GPU", "iGPU"))), None)


def cpu_temp_from(temps):
    return pick_temp(temps, ["CPU Package", "CPU Core Max", "CPU Core Average"])


def gpu_temp_from(temps):
    return pick_temp(temps, ["GPU Core", "GPU Hot Spot"])


def detect_disk_target():
    for target in ("C:\\", "/",):
        try:
            psutil.disk_usage(target)
            return target
        except Exception:
            continue
    return "/"


def collect_top_processes(limit=8):
    out = []
    for p in psutil.process_iter(["pid", "name", "memory_percent"]):
        try:
            name = p.info["name"] or "unknown"
            if name == "System Idle Process":
                continue
            out.append({
                "pid": p.info["pid"],
                "name": name,
                "cpu": p.cpu_percent(None),
                "mem": p.info["memory_percent"] or 0.0,
            })
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
    out.sort(key=lambda x: x["cpu"], reverse=True)
    return out[:limit]


def read_counters():
    try:
        disk_io = psutil.disk_io_counters()
    except Exception:
        disk_io = None
    try:
        net_io = psutil.net_io_counters()
    except Exception:
        net_io = None
    return {
        "disk_read": disk_io.read_bytes if disk_io else None,
        "disk_write": disk_io.write_bytes if disk_io else None,
        "net_sent": net_io.bytes_sent if net_io else None,
        "net_recv": net_io.bytes_recv if net_io else None,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://localhost:8000", help="monitor server URL")
    parser.add_argument("--interval", type=float, default=5.0, help="seconds between samples")
    parser.add_argument("--lhm-url", default=os.environ.get("LHM_URL", "http://127.0.0.1:8085"),
                        help="LibreHardwareMonitor HTTP server (sensor temps/fans/power)")
    args = parser.parse_args()

    endpoint = args.url.rstrip("/") + "/api/ingest"
    hostname = socket.gethostname() or "host"
    instance_id = f"agent-{hostname}-{uuid.uuid4().hex[:8]}"
    lhm_ok_logged = False
    lhm_warned = False

    disk_target = detect_disk_target()
    psutil.cpu_percent(None)
    prev = read_counters()
    prev_ts = time.time()
    top_cache = None
    last_top = 0.0

    print(f"Agent {instance_id} -> {endpoint} every {args.interval}s")
    while True:
        per_core = psutil.cpu_percent(interval=args.interval, percpu=True)
        now = time.time()
        cur = read_counters()
        dt = now - prev_ts

        metrics = {
            "cpu": round((sum(per_core) / len(per_core)) if per_core else 0.0, 2),
            "cpu_cores": per_core,
            "disk_read": None,
            "disk_write": None,
            "net_sent": None,
            "net_recv": None,
        }
        for k in ("disk_read", "disk_write", "net_sent", "net_recv"):
            if cur.get(k) is not None and prev.get(k) is not None and dt > 0:
                metrics[k] = round((cur[k] - prev[k]) / dt, 1)
        prev, prev_ts = cur, now

        vm = psutil.virtual_memory()
        metrics["mem_used"] = vm.total - vm.available
        metrics["mem_total"] = vm.total
        metrics["mem_percent"] = vm.percent
        metrics["swap_percent"] = psutil.swap_memory().percent

        disk = psutil.disk_usage(disk_target)
        metrics["disk_used"] = disk.used
        metrics["disk_total"] = disk.total
        metrics["disk_percent"] = disk.percent

        metrics["procs"] = len(psutil.pids())
        now_mono = time.time()
        if now_mono - last_top >= max(args.interval * 2, 10) or top_cache is None:
            top_cache = collect_top_processes()
            last_top = now_mono
        metrics["top_processes"] = top_cache

        temps, fans, powers = poll_lhm(args.lhm_url)
        if temps:
            metrics["temps"] = temps
            metrics["fans"] = fans
            metrics["powers"] = powers
            metrics["cpu_temp"] = cpu_temp_from(temps)
            metrics["gpu_temp"] = gpu_temp_from(temps)
            if not lhm_ok_logged:
                print(f"LHM connected: {len(temps)} temp / {len(fans or [])} fan / {len(powers or [])} power sensors")
                lhm_ok_logged = True
        else:
            metrics["temps"] = None
            metrics["fans"] = None
            metrics["powers"] = None
            metrics["cpu_temp"] = None
            metrics["gpu_temp"] = None
            if lhm_ok_logged:
                print("LHM unreachable — recording without sensor data")
                lhm_ok_logged = False
            elif not lhm_warned:
                print(f"LHM not reachable at {args.lhm_url} — temperatures/fans/power will be empty until it is running")
                lhm_warned = True

        try:
            requests.post(endpoint, json={"instance_id": instance_id, "hostname": hostname, "metrics": metrics}, timeout=3)
        except Exception as e:
            print(f"post failed: {e}")


if __name__ == "__main__":
    main()