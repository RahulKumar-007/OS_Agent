// ══════════════════════════════════════════════════
// SYSTEM MONITOR MODULE
// ══════════════════════════════════════════════════

const SystemMonitor = (() => {
  let pollTimer = null;
  let networkHistory = []; // [{sent, recv, ts}]
  const MAX_NET_HISTORY = 40;
  let prevNetBytes = null;

  // ── DOM refs ──────────────────────────────────
  const el = (id) => document.getElementById(id);

  // ── Start / Stop ──────────────────────────────
  let metricsTimer = null;
  let processesTimer = null;

  function initGlobal() {
    if (metricsTimer) return;
    fetchMetrics();
    metricsTimer = setInterval(() => {
      if (!document.hidden) fetchMetrics();
    }, 10000);
  }

  function start() {
    if (processesTimer) return;
    fetchMetrics();
    fetchProcesses();
    fetchIndexStatus();
    processesTimer = setInterval(() => {
      if (!document.hidden) {
        fetchMetrics();
        fetchProcesses();
        fetchIndexStatus();
      }
    }, 3000);
  }

  function stop() {
    if (processesTimer) {
      clearInterval(processesTimer);
      processesTimer = null;
    }
  }

  // ── Metrics ───────────────────────────────────
  async function fetchMetrics() {
    try {
      const res = await fetch(`${API_BASE}/api/system/metrics`);
      if (!res.ok) return;
      const m = await res.json();
      updateCpu(m.cpu);
      updateMemory(m.memory, m.swap);
      updateDisks(m.disks);
      updateNetwork(m.network, m.timestamp);
      updateGpu(m.gpu);
      updateUptime(m.uptime_seconds);

      // Global Sidebar and Tray vitals
      const cpuPct = m.cpu.percent;
      const ramPct = m.memory.percent;
      const diskPct = m.disks?.[0]?.percent || 0;

      updateVitalBar("gaugeCpuValue", "gaugeCpuBar", "vtCpuVal", "vtCpuBar", cpuPct);
      updateVitalBar("gaugeRamValue", "gaugeRamBar", "vtRamVal", "vtRamBar", ramPct);
      updateVitalBar("gaugeDiskValue", "gaugeDiskBar", "vtDiskVal", "vtDiskBar", diskPct);
    } catch (e) {
      console.warn("System metrics unavailable:", e);
    }
  }

  function updateVitalBar(sbValId, sbBarId, trayValId, trayBarId, pct) {
    const p = Math.max(0, Math.min(100, Math.round(pct)));
    const color = `hsl(${120 - (p / 100) * 120}, 90%, 55%)`;

    // Sidebar
    const sbVal = el(sbValId);
    const sbBar = el(sbBarId);
    if (sbVal) sbVal.textContent = p + "%";
    if (sbBar) {
      sbBar.style.width = p + "%";
      sbBar.style.background = color;
    }

    // Tray
    const trayVal = el(trayValId);
    const trayBar = el(trayBarId);
    if (trayVal) trayVal.textContent = p + "%";
    if (trayBar) {
      trayBar.style.width = p + "%";
      trayBar.style.background = color;
    }
  }

  function updateCpu(cpu) {
    const badge = el("cpuBadge");
    const cores = el("cpuCores");
    const foot = el("cpuFootnote");
    if (!badge) return;
    badge.textContent = `${Math.round(cpu.percent)}%`;
    if (cores && cpu.per_core) {
      cores.innerHTML = cpu.per_core.map((p, i) => {
        const pct = Math.round(p);
        const hue = 120 - (pct / 100) * 120;
        return `<div class="core-bar-wrap" title="Core ${i}: ${pct}%">
          <div class="core-bar" style="height:${Math.max(4, pct)}%;background:hsl(${hue},90%,55%)"></div>
          <span class="core-label">${i}</span>
        </div>`;
      }).join("");
    }
    if (foot) {
      const load = cpu.load_avg?.map(v => v.toFixed(2)).join(", ") || "—";
      foot.textContent = `${cpu.physical_cores}P / ${cpu.cores}L cores · ${cpu.freq_mhz || "—"} MHz · Load: ${load}`;
    }
  }

  function fmtBytes(b) {
    if (b == null) return "—";
    const u = ["B","KB","MB","GB","TB"];
    let i = 0;
    while (b >= 1024 && i < u.length - 1) { b /= 1024; i++; }
    return `${b.toFixed(1)} ${u[i]}`;
  }

  function updateMemory(mem, swap) {
    const badge = el("ramBadge");
    const meterFill = el("ramMeterFill");
    const foot = el("ramFootnote");
    const swapFill = el("swapMeterFill");
    const swapFoot = el("swapFootnote");
    if (badge) badge.textContent = `${Math.round(mem.percent)}%`;
    if (meterFill) {
      meterFill.style.width = `${mem.percent}%`;
      const hue = 120 - (mem.percent / 100) * 120;
      meterFill.style.background = `hsl(${hue},80%,50%)`;
    }
    if (foot) foot.textContent = `${fmtBytes(mem.used)} / ${fmtBytes(mem.total)} used`;
    if (swapFill && swap) {
      swapFill.style.width = `${swap.percent}%`;
    }
    if (swapFoot && swap) swapFoot.textContent = `Swap: ${fmtBytes(swap.used)} / ${fmtBytes(swap.total)}`;
  }

  function updateDisks(disks) {
    const list = el("diskList");
    if (!list || !disks) return;
    list.innerHTML = disks.map(d => {
      const hue = 120 - (d.percent / 100) * 120;
      return `<div class="disk-item">
        <div class="disk-label">
          <span class="disk-mount">${escapeHtml(d.mountpoint)}</span>
          <span class="disk-pct" style="color:hsl(${hue},80%,55%)">${Math.round(d.percent)}%</span>
        </div>
        <div class="disk-bar-bg"><div class="disk-bar-fill" style="width:${d.percent}%;background:hsl(${hue},80%,50%)"></div></div>
        <div class="disk-sub">${fmtBytes(d.used)} / ${fmtBytes(d.total)} · ${escapeHtml(d.fstype || "")} · ${escapeHtml(d.device)}</div>
      </div>`;
    }).join("");
  }

  function updateNetwork(net, ts) {
    const foot = el("networkFootnote");
    const canvas = el("networkSparkline");
    if (!net) return;

    let sentRate = 0, recvRate = 0;
    if (prevNetBytes && ts) {
      const dt = (ts - prevNetBytes.ts) || 1;
      sentRate = (net.bytes_sent - prevNetBytes.sent) / dt;
      recvRate = (net.bytes_recv - prevNetBytes.recv) / dt;
    }
    prevNetBytes = { sent: net.bytes_sent, recv: net.bytes_recv, ts };

    networkHistory.push({ sent: sentRate, recv: recvRate });
    if (networkHistory.length > MAX_NET_HISTORY) networkHistory.shift();

    if (foot) foot.textContent = `↓ ${fmtBytes(recvRate)}/s  ·  ↑ ${fmtBytes(sentRate)}/s  ·  Total ↓ ${fmtBytes(net.bytes_recv)}`;
    const vtNet = el("vtNetVal");
    if (vtNet) vtNet.textContent = `${fmtBytes(recvRate)}/s`;

    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    const w = canvas.width, h = canvas.height;
    ctx.clearRect(0, 0, w, h);

    const maxVal = Math.max(...networkHistory.map(p => Math.max(p.sent, p.recv)), 1);
    const drawLine = (data, color) => {
      ctx.strokeStyle = color;
      ctx.lineWidth = 1.5;
      ctx.beginPath();
      data.forEach((v, i) => {
        const x = (i / (MAX_NET_HISTORY - 1)) * w;
        const y = h - (v / maxVal) * (h - 4) - 2;
        i === 0 ? ctx.moveTo(x, y) : ctx.lineTo(x, y);
      });
      ctx.stroke();
    };
    drawLine(networkHistory.map(p => p.recv), "#4ff3ff");
    drawLine(networkHistory.map(p => p.sent), "#a78bfa");
  }

  function updateGpu(gpu) {
    const card = el("gpuCard");
    const badge = el("gpuBadge");
    const foot = el("gpuFootnote");
    if (!gpu || gpu.length === 0) { if (card) card.style.display = "none"; return; }
    if (card) card.style.display = "";
    const g = gpu[0];
    if (badge) badge.textContent = `${Math.round(g.utilization_percent)}%`;
    if (foot) foot.textContent = `${escapeHtml(g.name)} · ${fmtBytes(g.memory_used_mb * 1024 * 1024)}/${fmtBytes(g.memory_total_mb * 1024 * 1024)} · ${g.temperature_c}°C`;
  }

  function updateUptime(seconds) {
    const d = Math.floor(seconds / 86400);
    const h = Math.floor((seconds % 86400) / 3600);
    const m = Math.floor((seconds % 3600) / 60);
    const str = `${d}d ${h}h ${m}m`;

    const display = el("uptimeDisplay");
    if (display) display.textContent = str;

    const vtUptime = el("vtUptime");
    if (vtUptime) vtUptime.textContent = str;
  }

  // ── Processes ─────────────────────────────────
  async function fetchProcesses() {
    try {
      const res = await fetch(`${API_BASE}/api/system/processes?limit=30`);
      if (!res.ok) return;
      const data = await res.json();
      renderProcessTable(data.processes || []);
      const badge = el("processCountBadge");
      if (badge) badge.textContent = `${data.count} procs`;
    } catch (e) {}
  }

  function renderProcessTable(procs) {
    const tbody = el("processTableBody");
    if (!tbody) return;
    if (!procs.length) {
      tbody.innerHTML = `<tr><td colspan="6" class="muted">No processes</td></tr>`;
      return;
    }
    tbody.innerHTML = procs.slice(0, 30).map(p => {
      const cpuHue = 120 - (Math.min(p.cpu, 100) / 100) * 120;
      const memHue = 120 - (Math.min(p.memory, 100) / 100) * 120;
      const isZombie = p.status === "zombie";
      return `<tr class="${isZombie ? "zombie-proc" : ""}">
        <td class="proc-name" title="${escapeHtml(p.name)}">${escapeHtml(p.name.length > 22 ? p.name.slice(0, 22) + "…" : p.name)}${isZombie ? " 🧟" : ""}</td>
        <td>${p.pid}</td>
        <td class="muted">${escapeHtml(p.user || "—")}</td>
        <td style="color:hsl(${cpuHue},80%,55%)">${p.cpu.toFixed(1)}%</td>
        <td style="color:hsl(${memHue},80%,55%)">${p.memory.toFixed(1)}%</td>
        <td><button class="proc-kill-btn" onclick="SystemMonitor.killProcess(${p.pid}, false)" title="Terminate">⊗</button></td>
      </tr>`;
    }).join("");
  }

  async function killProcess(pid, force = false) {
    if (!confirm(`Terminate process ${pid}?`)) return;
    try {
      const res = await fetch(`${API_BASE}/api/system/kill?pid=${pid}&force=${force}`, { method: "POST" });
      const data = await res.json();
      if (res.ok) {
        showToast(`Sent SIGTERM to PID ${pid}`);
        fetchProcesses();
      } else {
        showToast(data.detail || "Kill failed", "error");
      }
    } catch (e) {
      showToast("Cannot reach backend", "error");
    }
  }

  // ── Search Index Status ───────────────────────
  async function fetchIndexStatus() {
    const card = el("indexStatusCard");
    if (!card) return;
    try {
      const res = await fetch(`${API_BASE}/api/index/status`);
      if (!res.ok) { card.style.display = "none"; return; }
      const d = await res.json();
      card.style.display = "";
      const pct = d.is_building ? Math.round((d.indexed / Math.max(d.total_to_index || 1, 1)) * 100) : 100;
      card.innerHTML = `
        <div class="card-header">
          <h3>Search Index</h3>
          <span class="metric-badge" id="indexBadge">${d.is_building ? "Building…" : "Ready"}</span>
        </div>
        <div class="metric-footnote">${d.total_indexed?.toLocaleString() || 0} files indexed · ${d.is_watching ? "🟢 Live watch" : "🔴 No watch"}</div>
        ${d.is_building ? `<div class="meter" style="margin-top:8px"><div class="meter-fill" style="width:${pct}%;background:var(--accent)"></div></div>` : ""}
        <div style="margin-top:10px;display:flex;gap:8px">
          <button class="btn btn-small btn-secondary" onclick="SystemMonitor.rebuildIndex()">🔄 Rebuild</button>
          <a class="btn btn-small btn-secondary" onclick="document.querySelector('[data-page=explorer]').click();document.getElementById('explorerSearchInput').focus()">🔍 Search</a>
        </div>
      `;
    } catch (e) {
      if (card) card.style.display = "none";
    }
  }

  async function rebuildIndex() {
    try {
      const res = await fetch(`${API_BASE}/api/index/rebuild`, { method: "POST" });
      if (res.ok) showToast("Index rebuild started");
      else showToast("Rebuild failed", "error");
    } catch (e) { showToast("Cannot reach backend", "error"); }
  }

  return { initGlobal, start, stop, killProcess, rebuildIndex };
})();

SystemMonitor.initGlobal();
