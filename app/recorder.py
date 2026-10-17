import time
import threading

import psutil


def detect_disk_target():
    for target in ("/host/c", "/host/d", "/data"):
        try:
            psutil.disk_usage(target)
            return target
        except Exception:
            continue
    return "/"


def read_counters():
    disk_io = None
    net_io = None
    try:
        disk_io = psutil.disk_io_counters()
    except Exception:
        pass
    try:
        net_io = psutil.net_io_counters()
    except Exception:
        pass
    return {
        "disk_read": disk_io.read_bytes if disk_io else None,
        "disk_write": disk_io.write_bytes if disk_io else None,
        "net_sent": net_io.bytes_sent if net_io else None,
        "net_recv": net_io.bytes_recv if net_io else None,
    }


def compute_rates(cur, prev, dt):
    if dt <= 0 or prev is None:
        return {}
    rates = {}
    for key, prev_val in prev.items():
        cur_val = cur.get(key)
        if cur_val is not None and prev_val is not None:
            rates[key] = (cur_val - prev_val) / dt
    return rates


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


def gather_static(disk_target):
    def safe(fn, default=None):
        try:
            return fn()
        except Exception:
            return default

    metrics = {
        "cpu": None,
        "cpu_cores": None,
        "mem_used": None,
        "mem_total": None,
        "mem_percent": None,
        "swap_percent": None,
        "disk_used": None,
        "disk_total": None,
        "disk_percent": None,
        "procs": None,
    }

    vm = safe(psutil.virtual_memory)
    if vm:
        metrics["mem_used"] = vm.total - vm.available
        metrics["mem_total"] = vm.total
        metrics["mem_percent"] = vm.percent

    sm = safe(psutil.swap_memory)
    if sm:
        metrics["swap_percent"] = sm.percent

    try:
        disk = psutil.disk_usage(disk_target)
        metrics["disk_used"] = disk.used
        metrics["disk_total"] = disk.total
        metrics["disk_percent"] = disk.percent
    except Exception:
        pass

    metrics["procs"] = safe(lambda: len(psutil.pids()))
    return metrics


class Recorder(threading.Thread):
    def __init__(self, db, session_id, interval, disk_target=None, on_live=None):
        super().__init__(daemon=True)
        self.db = db
        self.session_id = session_id
        self.interval = max(1.0, float(interval))
        self.stop_event = threading.Event()
        self.on_live = on_live or (lambda session_id, metrics: None)
        self.disk_target = disk_target or detect_disk_target()

    def run(self):
        psutil.cpu_percent(None)
        prev_counters = read_counters()
        prev_ts = time.time()
        last_top = 0.0

        while not self.stop_event.is_set():
            per_core = psutil.cpu_percent(interval=self.interval, percpu=True)
            now = time.time()
            counters = read_counters()
            rates = compute_rates(counters, prev_counters, now - prev_ts)
            prev_counters, prev_ts = counters, now

            metrics = gather_static(self.disk_target)
            if per_core:
                metrics["cpu_cores"] = per_core
                metrics["cpu"] = sum(per_core) / len(per_core)
            metrics.update(rates)
            top = None
            if now - last_top >= max(self.interval * 2, 10):
                try:
                    top = collect_top_processes()
                    last_top = now
                except Exception:
                    top = None
            live = dict(metrics)
            live["top_processes"] = top

            try:
                self.db.insert_sample(self.session_id, metrics)
            except Exception:
                pass

            self.on_live(self.session_id, live)

    def stop(self):
        self.stop_event.set()