const API = {
  status: async () => getJson("/api/status"),
  sessions: async () => getJson("/api/sessions"),
  data: async (scopeQ) => getJson(`/api/data?scope=${scopeQ}&max_points=2500`),
};

const COLORS = {
  cpu: "#4c9aff",
  coreAlpha: "rgba(139, 148, 158, 0.35)",
  mem: "#b392f0",
  swap: "#ff7b72",
  ioRead: "#3fb950",
  ioWrite: "#ffa657",
  netRx: "#40c8e0",
  netTx: "#f78166",
  disk: "#a371f7",
  grid: "rgba(36, 48, 64, 0.7)",
  tick: "#8b98a5",
};

const CORE_COLORS = ["#58a6ff", "#f78166", "#3fb950", "#d2a8ff", "#40c8e0", "#ffa657", "#ff7b72", "#79c0ff", "#7ee787", "#faa27c"];

const state = {
  scope: "current",
  sessionId: null,
  interval: 5,
  sessionsCount: -1,
  coreCount: 0,
};

const fmtBytes = (b) => {
  if (b == null) return "n/a";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let i = 0;
  let v = b;
  while (v >= 1024 && i < units.length - 1) { v /= 1024; i++; }
  return `${v >= 100 ? v.toFixed(0) : v >= 10 ? v.toFixed(1) : v.toFixed(2)} ${units[i]}`;
};
const fmtRate = (bps) => (bps == null ? "n/a" : `${fmtBytes(bps)}/s`);
const fmtPct = (p) => (p == null ? "n/a" : `${p.toFixed(1)}%`);
const fmtTime = (ms) => new Date(ms).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
const fmtDuration = (sec) => {
  if (sec == null || sec < 0) return "n/a";
  const h = Math.floor(sec / 3600);
  const m = Math.floor((sec % 3600) / 60);
  const s = Math.floor(sec % 60);
  if (h > 0) return `${h}h ${m}m`;
  if (m > 0) return `${m}m ${s}s`;
  return `${s}s`;
};

async function getJson(url) {
  const res = await fetch(url);
  if (!res.ok) {
    const text = await res.text().catch(() => "");
    throw new Error(`${res.status} ${res.statusText} ${text.slice(0, 200)}`);
  }
  return res.json();
}

function buildSeries(points, getter) {
  const out = [];
  let prevTs = null;
  const gapSec = state.interval * 5;
  for (const p of points) {
    if (prevTs !== null && p.ts - prevTs > gapSec) {
      out.push({ x: prevTs * 1000, y: null });
    }
    out.push({ x: p.ts * 1000, y: getter(p) });
    prevTs = p.ts;
  }
  return out;
}

function makeChart(canvasId, datasets, yMax, yTickFmt) {
  return new Chart(document.getElementById(canvasId), {
    type: "line",
    data: { datasets },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      animation: false,
      parsing: false,
      normalized: true,
      spanGaps: false,
      interaction: { mode: "nearest", intersect: false },
      plugins: {
        legend: {
          display: datasets.some((d) => !!d.label && d.showInLegend !== false),
          labels: {
            color: COLORS.tick,
            boxWidth: 12,
            boxHeight: 2,
            font: { size: 11 },
            filter: (li, cd) => cd.datasets[li.datasetIndex].showInLegend !== false,
          },
        },
        tooltip: {
          callbacks: {
            title: (items) => (items.length ? fmtTime(items[0].parsed.x) : ""),
            label: (ctx) => {
              const v = ctx.parsed.y;
              return v == null ? "" : `${ctx.dataset.label || "value"}: ${yTickFmt ? yTickFmt(v) : v.toFixed(1)}`;
            },
          },
        },
      },
      scales: {
        x: {
          type: "linear",
          ticks: { maxTicksLimit: 8, color: COLORS.tick, callback: (v) => fmtTime(v), font: { size: 11 } },
          grid: { color: COLORS.grid },
        },
        y: {
          suggestedMin: 0,
          suggestedMax: yMax,
          ticks: { color: COLORS.tick, callback: yTickFmt || ((v) => v), font: { size: 11 } },
          grid: { color: COLORS.grid },
        },
      },
    },
  });
}

let chartCpu, chartMem, chartDiskIo, chartNet, chartDiskSpace, chartTemps, chartFans, chartPowers;

function initCharts() {
  const base = { borderWidth: 2, pointRadius: 0, tension: 0.25 };
  chartCpu = makeChart("chartCpu", [{ ...base, label: "Average", borderColor: COLORS.cpu, backgroundColor: COLORS.cpu, data: [] }], 100, (v) => `${v.toFixed(0)}%`);
  chartMem = makeChart("chartMem", [
    { ...base, label: "Memory", borderColor: COLORS.mem, backgroundColor: COLORS.mem, data: [] },
    { ...base, label: "Swap", borderColor: COLORS.swap, backgroundColor: COLORS.swap, borderWidth: 1.2, data: [] },
  ], 100, (v) => `${v.toFixed(0)}%`);
  chartDiskIo = makeChart("chartDiskIo", [
    { ...base, label: "Read", borderColor: COLORS.ioRead, backgroundColor: COLORS.ioRead, data: [] },
    { ...base, label: "Write", borderColor: COLORS.ioWrite, backgroundColor: COLORS.ioWrite, data: [] },
  ], null, fmtRate);
  chartNet = makeChart("chartNet", [
    { ...base, label: "Download (Rx)", borderColor: COLORS.netRx, backgroundColor: COLORS.netRx, data: [] },
    { ...base, label: "Upload (Tx)", borderColor: COLORS.netTx, backgroundColor: COLORS.netTx, data: [] },
  ], null, fmtRate);
  chartDiskSpace = makeChart("chartDiskSpace", [
    { ...base, label: "Used", borderColor: COLORS.disk, backgroundColor: COLORS.disk, data: [] },
  ], 100, (v) => `${v.toFixed(0)}%`);
  chartTemps = makeChart("chartTemps", [], null, (v) => `${v.toFixed(0)}°C`);
  chartPowers = makeChart("chartPowers", [], null, (v) => `${v.toFixed(1)} W`);
  chartFans = makeChart("chartFans", [], null, (v) => `${v.toFixed(0)} RPM`);
}

const TEMPS_JUNK = /distance to|warning|critical|core #\d/i;
const TEMPS_PRIORITY = ["CPU Package", "CPU Core Max", "CPU Core Average", "GPU Core", "GPU Hot Spot", "NVMe", "Board"];
const POWERS_PRIORITY = ["CPU Package", "GPU Package", "GPU Power", "Battery"];

function dictKeys(points, picker, junkFilter, priority, cap) {
  const counts = new Map();
  const nonZero = new Map();
  for (const p of points) {
    const d = picker(p);
    if (!d) continue;
    for (const k of Object.keys(d)) {
      counts.set(k, (counts.get(k) || 0) + 1);
      if (d[k] !== 0) nonZero.set(k, true);
    }
  }
  let keys = [...counts.keys()].filter((k) => nonZero.has(k));
  if (junkFilter) keys = keys.filter((k) => !junkFilter.test(k));
  const pri = (k) => {
    const i = priority.findIndex((p) => k === p || k.startsWith(p));
    return i === -1 ? priority.length : i;
  };
  keys.sort((a, b) => pri(a) - pri(b) || a.localeCompare(b));
  return keys.slice(0, cap);
}

function updateDictChart(chart, points, picker, junkFilter, priority, cap = 8) {
  const keys = dictKeys(points, picker, junkFilter, priority, cap);
  const holder = chart.canvas.closest(".chart-holder");
  let emptyEl = holder.querySelector(".chart-empty");
  if (keys.length === 0) {
    if (!emptyEl) {
      emptyEl = document.createElement("div");
      emptyEl.className = "chart-empty";
      holder.appendChild(emptyEl);
    }
    emptyEl.textContent = chart === chartFans
      ? "No fan sensors detected on this hardware - see README limitations."
      : "No sensor data recorded yet.";
    chart.canvas.style.display = "none";
    return;
  }
  if (emptyEl) emptyEl.remove();
  chart.canvas.style.display = "";
  const sig = keys.join("|");
  if (chart.$sig !== sig) {
    chart.$sig = sig;
    chart.data.datasets = keys.map((k, i) => ({
      label: k,
      borderColor: CORE_COLORS[i % CORE_COLORS.length],
      backgroundColor: "transparent",
      borderWidth: 1.6,
      pointRadius: 0,
      tension: 0.25,
      parsing: false,
      spanGaps: false,
      data: [],
    }));
  }
  chart.data.datasets.forEach((ds, i) => {
    const key = keys[i];
    ds.data = buildSeries(points, (p) => {
      const d = picker(p);
      return d ? d[key] : null;
    });
  });
  chart.options.plugins.legend.display = true;
}

function updateCpuDatasets(points) {
  const maxCores = points.reduce((m, p) => Math.max(m, (p.cpu_cores || []).length), 0);
  if (maxCores !== state.coreCount) {
    state.coreCount = maxCores;
    const coreSets = [];
    for (let i = 0; i < maxCores; i++) {
      coreSets.push({
        label: `Core ${i}`,
        showInLegend: false,
        borderColor: CORE_COLORS[i % CORE_COLORS.length],
        backgroundColor: "transparent",
        borderWidth: 1,
        borderDash: [3, 3],
        pointRadius: 0,
        tension: 0.25,
        parsing: false,
        spanGaps: false,
        data: [],
      });
    }
    chartCpu.data.datasets = [
      { label: "Average", borderColor: COLORS.cpu, backgroundColor: COLORS.cpu, borderWidth: 2, pointRadius: 0, tension: 0.25, parsing: false, spanGaps: false, data: [] },
      ...coreSets,
    ];
  }
  const sets = chartCpu.data.datasets;
  sets[0].data = buildSeries(points, (p) => p.cpu);
  for (let i = 1; i < sets.length; i++) {
    const idx = i - 1;
    sets[i].data = buildSeries(points, (p) => (p.cpu_cores ? p.cpu_cores[idx] : null));
  }
  chartCpu.update("none");
}

function setXRange(chart, points) {
  const opts = chart.options.scales.x;
  if (!points.length) {
    delete opts.min;
    delete opts.max;
    return;
  }
  const t0 = points[0].ts * 1000;
  const t1 = points[points.length - 1].ts * 1000;
  const pad = Math.max(30000, (t1 - t0) * 0.04);
  opts.min = t0 - pad;
  opts.max = t1 + pad;
}

function setDotVisibility(charts, points) {
  const r = points.length <= 2 ? 2.5 : 0;
  for (const chart of charts) {
    chart.data.datasets.forEach((ds) => { ds.pointRadius = r; });
  }
}

function updateCharts(points) {
  const allCharts = [chartCpu, chartMem, chartDiskIo, chartNet, chartDiskSpace, chartTemps, chartPowers, chartFans];
  setDotVisibility(allCharts, points);
  updateCpuDatasets(points);
  chartMem.data.datasets[0].data = buildSeries(points, (p) => p.mem_percent);
  chartMem.data.datasets[1].data = buildSeries(points, (p) => p.swap_percent);
  chartDiskIo.data.datasets[0].data = buildSeries(points, (p) => p.disk_read);
  chartDiskIo.data.datasets[1].data = buildSeries(points, (p) => p.disk_write);
  chartNet.data.datasets[0].data = buildSeries(points, (p) => p.net_recv);
  chartNet.data.datasets[1].data = buildSeries(points, (p) => p.net_sent);
  chartDiskSpace.data.datasets[0].data = buildSeries(points, (p) => p.disk_percent);
  updateDictChart(chartTemps, points, (p) => p.temps, TEMPS_JUNK, TEMPS_PRIORITY);
  updateDictChart(chartPowers, points, (p) => p.powers, null, POWERS_PRIORITY);
  updateDictChart(chartFans, points, (p) => p.fans, null, [], 8);
  for (const c of allCharts) {
    if (c.canvas.style.display === "none") continue;
    setXRange(c, points);
    c.update("none");
  }
}

function renderStatus(status, data) {
  const pill = document.getElementById("statusPill");
  const text = document.getElementById("statusText");
  if (status.recording) {
    pill.className = "pill live";
    text.textContent = "Recording";
  } else {
    pill.className = "pill idle";
    text.textContent = "Idle";
  }

  const src = status.sample_source === "agent" ? "host agent" : status.sample_source === "internal" ? "container" : "n/a";
  document.getElementById("metaText").textContent =
    `every ${status.interval}s · source: ${src} · ${status.sessions_count} recording${status.sessions_count === 1 ? "" : "s"}`;

  const s = status.sample;
  document.getElementById("cardCpu").textContent = fmtPct(s ? s.cpu : null);
  const cpuParts = [];
  if (s && s.cpu_temp != null) cpuParts.push(`temp ${s.cpu_temp.toFixed(0)}°C`);
  if (s && s.gpu_temp != null) cpuParts.push(`gpu ${s.gpu_temp.toFixed(0)}°C`);
  if (s) cpuParts.push(`${(s.cpu_cores || []).length} cores · swap ${fmtPct(s.swap_percent)}`);
  document.getElementById("cardCpuSub").textContent = s ? cpuParts.join(" · ") : "--";
  document.getElementById("cardMem").textContent = fmtPct(s ? s.mem_percent : null);
  document.getElementById("cardMemSub").textContent = s ? `${fmtBytes(s.mem_used)} / ${fmtBytes(s.mem_total)}` : "--";
  document.getElementById("cardDisk").textContent = fmtPct(s ? s.disk_percent : null);
  document.getElementById("cardDiskSub").textContent = s ? `${fmtBytes(s.disk_used)} / ${fmtBytes(s.disk_total)} (${status.disk_target})` : "--";
  document.getElementById("cardNet").textContent = s ? `${fmtRate(s.net_recv)}` : "--";
  document.getElementById("cardNetSub").textContent = s ? `up ${fmtRate(s.net_sent)}` : "--";

  const strip = document.getElementById("sessionStrip");
  if (status.current_session) {
    const started = new Date(status.current_session.started_at * 1000).toLocaleString();
    strip.textContent = `Current recording #${status.current_session.id} started ${started} · sampling every ${status.interval}s · ${fmtDuration((Date.now() / 1000) - status.current_session.started_at)} elapsed`;
  } else {
    strip.textContent = "No recording yet — waiting for first sample...";
  }

  renderTopProcs(status);
  renderSensorNotice(status);

  const footer = document.getElementById("footer");
  const counter = data.points.length;
  const scopeName = state.scope === "all" ? "All recordings" : state.scope === "current" ? "Current recording" : `Session #${state.sessionId}`;
  footer.textContent = `Showing: ${scopeName} — ${counter} point${counter === 1 ? "" : "s"} plotted (server downsamples to fit). Last updated ${new Date().toLocaleTimeString()}.`;
}

function renderSensorNotice(status) {
  if (status.sensors_available) { hideNotice(); return; }
  if (status.mode === "internal") {
    showNotice("Temperatures, fans and power require host agent mode: set METRICS_MODE=agent in docker-compose.yml and run 'python host_agent.py' on this PC with LibreHardwareMonitor (admin) running.");
  } else if (!status.recording) {
    showNotice("Idle - start the host agent on this PC: 'python host_agent.py' (with LibreHardwareMonitor running as admin, HTTP server on 127.0.0.1:8085).");
  } else {
    showNotice("LibreHardwareMonitor not reachable - temperatures/fans/power charts are empty. Start LHM as admin with its HTTP server enabled on 127.0.0.1:8085.");
  }
}

function renderTopProcs(status) {
  const holder = document.getElementById("topProcs");
  const tops = status.top_processes;
  if (!tops) return;
  if (!tops.length) {
    holder.innerHTML = `<div class="empty">No data yet. Top processes come from the latest sample.</div>`;
    return;
  }
  let html = `<table><thead><tr><th>Process</th><th>PID</th><th>CPU %</th><th>MEM %</th></tr></thead><tbody>`;
  for (const p of tops) {
    html += `<tr><td>${escapeHtml(String(p.name || "unknown").slice(0, 40))}</td><td>${p.pid}</td><td class="num">${(p.cpu || 0).toFixed(1)}</td><td class="num">${(p.mem || 0).toFixed(1)}</td></tr>`;
  }
  html += `</tbody></table>`;
  holder.innerHTML = html;
}

function escapeHtml(str) {
  return str.replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function showNotice(msg) {
  const el = document.getElementById("notice");
  el.textContent = msg;
  el.classList.remove("hidden");
}
function hideNotice() {
  document.getElementById("notice").classList.add("hidden");
}

async function refreshSessions(selective = true) {
  try {
    const { sessions } = await API.sessions();
    const select = document.getElementById("scopeSelect");
    const wanted = state.scope === "session" ? `session:${state.sessionId}` : state.scope;
    select.querySelectorAll("optgroup, option[value^='session:']").forEach((el) => el.remove());
    const past = sessions.slice(1);
    if (past.length) {
      const group = document.createElement("optgroup");
      group.label = "Previous recordings";
      for (const s of past) {
        const opt = document.createElement("option");
        opt.value = `session:${s.id}`;
        const started = new Date(s.started_at * 1000);
        const label = `#${s.id} · ${started.toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" })} · ${s.sample_count || 0} samples`;
        opt.textContent = label;
        group.appendChild(opt);
      }
      select.appendChild(group);
    }
    if (selective) {
      for (const opt of select.options) {
        if (opt.value === wanted) { select.value = wanted; break; }
      }
    } else {
      select.value = "current";
    }
  } catch (e) {
    showNotice(`Failed to load recordings list: ${e.message}`);
  }
}

function scopeQuery() {
  if (state.scope === "all") return "all";
  if (state.scope === "current") return "current";
  return `session&session_id=${encodeURIComponent(state.sessionId)}`;
}

async function tick() {
  try {
    const [status, data] = await Promise.all([API.status(), API.data(scopeQuery())]);
    state.interval = status.interval;
    renderStatus(status, data);
    updateCharts(data.points);
    if (status.sessions_count !== state.sessionsCount) {
      const hadCount = state.sessionsCount !== -1;
      state.sessionsCount = status.sessions_count;
      await refreshSessions(!hadCount ? false : true);
    }
  } catch (e) {
    showNotice(`Connection issue: ${e.message} — retrying...`);
  }
}

function init() {
  initCharts();
  const select = document.getElementById("scopeSelect");
  select.addEventListener("change", () => {
    const v = select.value;
    if (v === "all" || v === "current") {
      state.scope = v;
      state.sessionId = null;
    } else if (v.startsWith("session:")) {
      state.scope = "session";
      state.sessionId = Number(v.slice(8));
    }
    tick();
  });
  tick();
  setInterval(tick, 3000);
}

init();