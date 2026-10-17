import json
import math
import os
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Dict, Optional

from fastapi import FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .database import Database, VALUE_COLUMNS
from .recorder import Recorder, detect_disk_target

METRICS_DB = os.environ.get("METRICS_DB", "/data/metrics.db")
SAMPLE_INTERVAL = max(1.0, float(os.environ.get("SAMPLE_INTERVAL", "5")))
METRICS_MODE = os.environ.get("METRICS_MODE", "internal").strip().lower()

db: Optional[Database] = None
recorder: Optional[Recorder] = None
LIVE: Dict[str, Any] = {}
START_TS = time.time()


def on_internal_sample(session_id, metrics):
    LIVE["internal"] = {"session_id": session_id, "snapshot": metrics, "ts": time.time()}


def freshness_threshold():
    return max(SAMPLE_INTERVAL * 3, 15)


@asynccontextmanager
async def lifespan(app):
    global db, recorder
    db = Database(METRICS_DB)
    if METRICS_MODE == "internal":
        hostname = os.environ.get("MONITOR_HOSTNAME") or "container"
        db.end_active_sessions_by_source("internal")
        session_id = db.create_session("internal", source_id=f"{hostname}-internal", hostname=hostname)
        recorder = Recorder(db, session_id, SAMPLE_INTERVAL, disk_target=detect_disk_target(), on_live=on_internal_sample)
        recorder.start()
    try:
        yield
    finally:
        if recorder is not None:
            recorder.stop()
            recorder.join(timeout=5)
        if db is not None:
            latest = db.latest_session()
            if latest is not None and latest["ended_at"] is None:
                db.end_session(latest["id"])


app = FastAPI(title="Performance Monitor", lifespan=lifespan)


class IngestBody(BaseModel):
    instance_id: str
    hostname: Optional[str] = None
    metrics: Dict[str, Any] = {}


def _parse_json_dict(raw):
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else None
    except Exception:
        return None


def pick_temp(temps, candidates):
    for c in candidates:
        if c in temps:
            return temps[c]
    return None


def derive_temps(temps):
    if not temps:
        return None, None
    cpu_temp = pick_temp(temps, ["CPU Package", "CPU Core Max", "CPU Core Average"])
    gpu_temp = pick_temp(temps, ["GPU Core", "GPU Hot Spot"])
    return cpu_temp, gpu_temp


def clean_point(row):
    temps = _parse_json_dict(row["temps"])
    fans = _parse_json_dict(row["fans"])
    powers = _parse_json_dict(row["powers"])
    cpu_temp, gpu_temp = derive_temps(temps)
    point = {
        "ts": round(row["ts"], 3),
        "cpu": round(row["cpu"], 2) if row["cpu"] is not None else None,
        "cpu_cores": None,
        "mem_used": row["mem_used"],
        "mem_total": row["mem_total"],
        "mem_percent": round(row["mem_percent"], 2) if row["mem_percent"] is not None else None,
        "swap_percent": round(row["swap_percent"], 2) if row["swap_percent"] is not None else None,
        "disk_used": row["disk_used"],
        "disk_total": row["disk_total"],
        "disk_percent": round(row["disk_percent"], 2) if row["disk_percent"] is not None else None,
        "disk_read": round(row["disk_read"], 1) if row["disk_read"] is not None else None,
        "disk_write": round(row["disk_write"], 1) if row["disk_write"] is not None else None,
        "net_sent": round(row["net_sent"], 1) if row["net_sent"] is not None else None,
        "net_recv": round(row["net_recv"], 1) if row["net_recv"] is not None else None,
        "procs": row["procs"],
        "temps": temps,
        "fans": fans,
        "powers": powers,
        "cpu_temp": cpu_temp,
        "gpu_temp": gpu_temp,
    }
    raw_cores = row["cpu_cores"]
    if raw_cores:
        try:
            cores = json.loads(raw_cores)
            if isinstance(cores, list):
                point["cpu_cores"] = [round(c, 2) for c in cores]
        except Exception:
            pass
    return point


def normalize_sample(metrics, ts):
    point = {
        "ts": round(ts, 3),
        "cpu": metrics.get("cpu"),
        "cpu_cores": metrics.get("cpu_cores"),
        "mem_used": metrics.get("mem_used"),
        "mem_total": metrics.get("mem_total"),
        "mem_percent": metrics.get("mem_percent"),
        "swap_percent": metrics.get("swap_percent"),
        "disk_used": metrics.get("disk_used"),
        "disk_total": metrics.get("disk_total"),
        "disk_percent": metrics.get("disk_percent"),
        "disk_read": metrics.get("disk_read"),
        "disk_write": metrics.get("disk_write"),
        "net_sent": metrics.get("net_sent"),
        "net_recv": metrics.get("net_recv"),
        "procs": metrics.get("procs"),
        "temps": metrics.get("temps"),
        "fans": metrics.get("fans"),
        "powers": metrics.get("powers"),
        "cpu_temp": metrics.get("cpu_temp"),
        "gpu_temp": metrics.get("gpu_temp"),
    }
    cpu_temp, gpu_temp = derive_temps(point["temps"])
    if point["cpu_temp"] is None:
        point["cpu_temp"] = cpu_temp
    if point["gpu_temp"] is None:
        point["gpu_temp"] = gpu_temp
    return point


def downsample(points, max_points):
    n = len(points)
    if n <= max_points:
        return points
    step = math.ceil(n / max_points)
    out = points[::step]
    if out[-1] is not points[-1]:
        out.append(points[-1])
    return out


@app.get("/api/status")
def api_status():
    threshold = freshness_threshold()
    sample = None
    top_processes = None
    source = None
    if LIVE:
        best_key = None
        best_age = None
        for key, entry in LIVE.items():
            age = time.time() - entry["ts"]
            if best_age is None or age < best_age:
                best_key, best_age = key, age
        if best_key is not None and best_age <= threshold:
            entry = LIVE[best_key]
            snap = dict(entry["snapshot"])
            top_processes = snap.pop("top_processes", None)
            sample = normalize_sample(snap, entry["ts"])
            source = best_key
    if sample is None and db is not None:
        row = db.latest_sample()
        if row is not None:
            sample = clean_point(row)

    current = None
    if LIVE.get("internal", {}).get("session_id"):
        current = db.session_by_id(LIVE["internal"]["session_id"]) if db else None
    elif db is not None:
        current = db.latest_session()

    recording = False
    if recorder is not None and recorder.is_alive():
        recording = True
    elif LIVE.get("agent") is not None and (time.time() - LIVE["agent"]["ts"]) <= threshold:
        recording = True

    disk_target = recorder.disk_target if recorder is not None else detect_disk_target()
    sessions_count = len(db.list_sessions()) if db else 0
    return {
        "mode": METRICS_MODE,
        "interval": SAMPLE_INTERVAL,
        "disk_target": disk_target,
        "recording": recording,
        "sample_source": source,
        "sensors_available": bool(sample and sample.get("temps")),
        "current_session": serialize_session(current) if current is not None else None,
        "sessions_count": sessions_count,
        "sample": sample,
        "top_processes": top_processes,
    }


def serialize_session(row, include_counts=False):
    data = {
        "id": row["id"],
        "started_at": row["started_at"],
        "ended_at": row["ended_at"],
        "source": row["source"],
        "hostname": row["hostname"],
    }
    if include_counts:
        data["sample_count"] = row["sample_count"] if "sample_count" in row.keys() else None
        data["first_ts"] = row["first_ts"] if "first_ts" in row.keys() else None
        data["last_ts"] = row["last_ts"] if "last_ts" in row.keys() else None
    return data


@app.get("/api/sessions")
def api_sessions():
    rows = db.list_sessions()
    sessions = []
    for r in rows:
        data = serialize_session(r, include_counts=True)
        sessions.append(data)
    return {"sessions": sessions}


@app.get("/api/data")
def api_data(scope: str = "current", session_id: Optional[int] = None, max_points: int = 3000):
    max_points = max(100, min(max_points, 20000))
    session = None
    ids = None
    if scope == "all":
        ids = None
    elif scope == "current":
        latest = db.latest_session()
        if latest is None:
            return {"scope": "current", "session": None, "points": []}
        session = serialize_session(latest)
        ids = [latest["id"]]
    elif scope == "session":
        if session_id is None:
            raise HTTPException(status_code=422, detail="session_id required for scope=session")
        srow = db.session_by_id(session_id)
        if srow is None:
            raise HTTPException(status_code=404, detail="session not found")
        session = serialize_session(srow)
        ids = [session_id]
    else:
        raise HTTPException(status_code=422, detail="scope must be one of: all, current, session")

    rows = db.samples(ids)
    points = [clean_point(r) for r in rows]
    points = downsample(points, max_points)
    return {"scope": scope, "session": session, "points": points}


@app.post("/api/ingest")
def api_ingest(body: IngestBody):
    if METRICS_MODE != "agent":
        raise HTTPException(status_code=409, detail="ingest disabled: METRICS_MODE is not 'agent'")
    metrics = {k: body.metrics.get(k) for k in VALUE_COLUMNS}
    sess = db.active_agent_session(body.instance_id)
    if sess is None:
        if body.hostname:
            db.end_active_sessions_for_host(body.hostname)
        sid = db.create_session("agent", source_id=body.instance_id, hostname=body.hostname)
    else:
        sid = sess["id"]
    db.insert_sample(sid, metrics)
    snapshot = dict(body.metrics)
    snapshot["ts"] = time.time()
    LIVE["agent"] = {"session_id": sid, "snapshot": snapshot, "ts": time.time()}
    return {"ok": True, "session_id": sid}


app.mount("/", StaticFiles(directory=str(Path(__file__).parent / "static"), html=True), name="static")