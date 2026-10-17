import argparse
import socket
import time
import uuid

import psutil
import requests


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
            out.append({
                "pid": p.info["pid"],
                "name": p.info["name"] or "unknown",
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
    args = parser.parse_args()

    endpoint = args.url.rstrip("/") + "/api/ingest"
    hostname = socket.gethostname() or "host"
    instance_id = f"agent-{hostname}-{uuid.uuid4().hex[:8]}"

    disk_target = detect_disk_target()
    psutil.cpu_percent(None)
    prev = read_counters()
    prev_ts = time.time()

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
        metrics["top_processes"] = collect_top_processes()

        try:
            requests.post(endpoint, json={"instance_id": instance_id, "hostname": hostname, "metrics": metrics}, timeout=3)
        except Exception as e:
            print(f"post failed: {e}")


if __name__ == "__main__":
    main()