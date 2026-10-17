# Performance Monitor

A Dockerized PC performance recorder + dashboard. When it starts, it samples your PC's resources every few seconds, stores everything persistently in SQLite, and serves a dashboard at `http://localhost:8000`.

**Slicer feature:** the dashboard has a filter dropdown — choose **All recordings** (full history including the current one), **Current recording only**, or jump to any specific past recording.

## What gets recorded

Every sample (default every 5s) stores: CPU % (average + per core), memory used/total %, swap %, disk space used/total %, disk read/write rate, network recv/send rate, process count, plus a live top-processes table.

## Quick start

```powershell
docker compose up --build
```

Then open **http://localhost:8000**. Data persists in the `perfmon-data` Docker volume — recreate/upgrade the container freely, history survives.

Stop with `Ctrl+C`, or run detached:

```powershell
docker compose up -d
docker compose logs -f        # watch it work
```

## Two sampling modes

Docker Desktop on Windows runs containers inside a WSL2 VM, so a container can only *approximate* host CPU/RAM. Pick the mode that fits you:

| Mode | What it measures | Setup |
|---|---|---|
| `internal` (default) | Docker VM resources; **real disk usage** of `C:\` (bind-mounted read-only) | none — just `docker compose up` |
| `agent` | **True Windows host** CPU, RAM, disk, network, top processes | run `host_agent.py` natively on your PC |

### Accurate host metrics (agent mode)

1. In `docker-compose.yml` set `METRICS_MODE: "agent"`
2. Start the stack: `docker compose up -d --build`
3. On your Windows host (needs Python):

```powershell
pip install psutil requests
python host_agent.py --url http://localhost:8000 --interval 5
```

The agent registers itself as a new recording each time it starts (previous one is closed automatically).

## Dashboard

- **Cards**: live CPU / memory / disk / network snapshot
- **Charts**: CPU (avg + per core), Memory + Swap %, Disk I/O rates, Network rates, Disk space %
- **Slicer** (top-right): *All recordings* vs *Current recording only*, plus a picker for each past recording
- **Top processes** table from the latest sample
- Dashboard auto-refreshes every 3s

## Configuration (docker-compose.yml environment)

| Variable | Default | Meaning |
|---|---|---|
| `SAMPLE_INTERVAL` | `5` | seconds between samples |
| `METRICS_MODE` | `internal` | `internal` or `agent` |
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

- In `internal` mode, CPU/RAM/net numbers reflect the Docker (WSL2) VM — a good proxy for host load, but not exact. Disk space is exact. Use `agent` mode for exact host figures.
- Chart.js loads from CDN, so first dashboard load needs internet.