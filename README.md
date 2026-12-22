# Performance Monitor

A Dockerized PC performance recorder + dashboard. A tiny agent runs natively on your Windows PC, samples resources every few seconds, and pushes them to the Dockerized recorder, which stores everything persistently in SQLite and serves a dashboard at `http://localhost:8000`.

**Slicer feature:** the dashboard has a filter dropdown — choose **All recordings** (full history including the current one), **Current recording only**, or jump to any specific past recording.

## What gets recorded

Every sample (default every 5s): CPU % (average + per core), memory used/total %, swap %, disk space used/total %, disk read/write rate, network recv/send rate, process count, live top-processes table — plus, when LibreHardwareMonitor is running: **temperatures** (CPU package/cores, GPU core/hot spot, NVMe), **fan RPMs** (if the hardware exposes them), and **power draw** (CPU package, GPU, battery).

## Quick start

1. **Start the stack:**

```powershell
docker compose up --build -d
```

2. **Run the host agent** (on the Windows PC being monitored; needs Python):

```powershell
pip install psutil requests
python host_agent.py
```

3. Open **http://localhost:8000**.

For temperature/fan/power data, also keep **LibreHardwareMonitor** running — see "Sensor temperatures, fans, power" below.

Data persists in the `perfmon-data` Docker volume — recreate/upgrade the container freely, history survives.

## Sensor temperatures, fans, power (LibreHardwareMonitor)

Windows exposes no standard API for CPU temps or fan RPMs (both need kernel-driver access), so the agent reads them from [LibreHardwareMonitor](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor) (LHM), which must run natively with admin rights:

1. Download `LibreHardwareMonitor.zip` from the [latest release](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor/releases/latest) and extract to a permanent folder (e.g. `C:\Tools\LibreHardwareMonitor`)
2. Right-click `LibreHardwareMonitor.exe` → **Run as administrator** (loads the sensor driver)
3. **Options → HTTP Server**: Enable, Address `127.0.0.1`, Port `8085`, Save
4. Verify: open `http://127.0.0.1:8085/data.json` in a browser — you should see a JSON sensor tree
5. Keep LHM open while recording; closing it just makes temps/fans/power charts go empty (everything else keeps recording)

Agent options: `python host_agent.py --url http://localhost:8000 --interval 5 --lhm-url http://127.0.0.1:8085` (or set `LHM_URL`).

Optional autostart: Task Scheduler → task with trigger "At log on" and "Run with highest privileges" pointing at `host_agent.py`.

## Two sampling modes

| Mode | What it measures | Setup |
|---|---|---|
| `agent` (default) | **True Windows host** CPU, RAM, disk, network, top processes + temps/fans/power via LHM | run `host_agent.py` natively |
| `internal` | Docker VM (WSL2) resources; real disk usage of `C:\` via read-only bind mount; no temps/fans | none — just `docker compose up` |

Set via `METRICS_MODE` in `docker-compose.yml`. A container can never see Windows host sensors itself — WSL2 doesn't pass them through — hence the agent architecture.

## Dashboard

- **Cards**: live CPU (with CPU/GPU temp chips when available) / memory / disk / network snapshot
- **Charts**: CPU (avg + per core), Memory + Swap %, Disk I/O rates, Network rates, Disk space %, Temperatures °C, Power draw W, Fans RPM
- **Slicer** (top-right): *All recordings* vs *Current recording only*, plus a picker for each past recording
- **Top processes** table from the latest sample
- Dashboard auto-refreshes every 3s

## Configuration (docker-compose.yml environment)

| Variable | Default | Meaning |
|---|---|---|
| `SAMPLE_INTERVAL` | `5` | seconds between samples (server-side; agent has its own `--interval`) |
| `METRICS_MODE` | `agent` | `agent` (push from host_agent.py) or `internal` (sample in container) |
| `METRICS_DB` | `/data/metrics.db` | SQLite path inside the container |

## Data / backup

```powershell
docker exec perf-monitor python -c "import shutil; shutil.copy('/data/metrics.db', '/tmp/m.db')"
docker cp perf-monitor:/tmp/m.db ./backup.db
```

Wipe history: `docker volume rm performance-monitor_perfmon-data` (volume name may differ per folder; check with `docker volume ls`).

Edit the compose bind mount `source:` if Windows is installed on a drive other than `C:\` — that drives whose free/used space chart you see.

## Project layout

```
app/main.py        FastAPI app: API + static dashboard + session/recorder lifecycle
app/recorder.py    psutil sampling thread (CPU/cores, RAM, swap, disk, net, procs)
app/database.py    SQLite schema + queries (WAL, thread-safe)
app/static/        Dashboard (vanilla JS + Chart.js)
host_agent.py      Optional native host agent -> POST /api/ingest
```

## API

- `GET /api/status` — live snapshot + recorder state
- `GET /api/sessions` — all recordings with sample counts
- `GET /api/data?scope=all|current|session&session_id=N&max_points=2500` — series data (auto-downsampled)
- `POST /api/ingest` — host agent pushes a sample

## Notes & limitations

- **Fan RPM**: many laptops (e.g. some ASUS TUF gaming models) keep fan speeds in an embedded controller that LHM cannot read, so the Fans chart may stay empty on such hardware. CPU/GPU/NVMe temperatures and power draw work normally.
- **No authentication**: the API (including `POST /api/ingest`) has no auth by design — it is meant for localhost/LAN use. Don't expose port 8000 directly to the internet.
- Sensor history only starts once LHM is actually running; earlier samples just have NULL sensor fields (charts skip them).
- LHM needs elevation every session; some locked-down OEM firmware blocks sensor access entirely.
- In `internal` mode, temps/fans/power are never available (container sees the WSL2 VM, which hides host sensors).
- Chart.js loads from CDN, so first dashboard load needs internet.