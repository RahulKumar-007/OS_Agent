/**
 * NetRunner Mission Control — Live Background Jobs, Thinking Stream & Report Reader
 * Connects to /api/background/* and listens to /ws EventHub broadcasts.
 */
const BackgroundMission = (function () {
  let jobs = [];
  let reports = [];
  let selectedJobId = null;
  let selectedReportId = null;
  let ws = null;
  let reconnectTimer = null;
  let initialized = false;
  let autoBackgroundOnDelegate = true;

  function esc(val) {
    return String(val ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function fmtTime(iso) {
    if (!iso) return "";
    try {
      return new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
    } catch {
      return "";
    }
  }

  function fmtDate(iso) {
    if (!iso) return "";
    try {
      return new Date(iso).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
    } catch {
      return "";
    }
  }

  // Strictly safe Markdown-to-HTML renderer (escapes HTML first & protects inline/fenced code)
  function renderSafeMarkdown(md) {
    const rawLines = String(md || "").replace(/\r\n/g, "\n").split("\n");
    const out = [];
    let inList = false;
    let inOrdered = false;
    let inTable = false;
    let inCode = false;
    let codeBuf = [];

    const closeLists = () => {
      if (inList) { out.push("</ul>"); inList = false; }
      if (inOrdered) { out.push("</ol>"); inOrdered = false; }
    };
    const closeTable = () => {
      if (inTable) { out.push("</tbody></table></div>"); inTable = false; }
    };
    const closeCode = () => {
      if (inCode) {
        out.push(`<pre class="md-pre"><code>${esc(codeBuf.join("\n"))}</code></pre>`);
        codeBuf = [];
        inCode = false;
      }
    };
    const formatInline = (text) => {
      const codeSpans = [];
      let s = esc(text).replace(/`([^`]+)`/g, (_m, code) => {
        const idx = codeSpans.push(`<code>${code}</code>`) - 1;
        return `\u0000CODE${idx}\u0000`;
      });
      s = s.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
      s = s.replace(/\*([^*]+)\*/g, "<em>$1</em>");
      s = s.replace(/\u0000CODE(\d+)\u0000/g, (_m, idx) => codeSpans[Number(idx)] || "");
      return s;
    };

    for (let i = 0; i < rawLines.length; i++) {
      const line = rawLines[i];
      const trimmed = line.trim();

      if (trimmed.startsWith("```")) {
        closeLists();
        closeTable();
        if (inCode) closeCode();
        else inCode = true;
        continue;
      }
      if (inCode) {
        codeBuf.push(line);
        continue;
      }

      if (!trimmed) {
        closeLists();
        closeTable();
        continue;
      }

      if (/^---+$/.test(trimmed)) {
        closeLists();
        closeTable();
        out.push('<hr class="md-hr" />');
        continue;
      }

      // Markdown table row
      if (trimmed.startsWith("|") && trimmed.endsWith("|")) {
        closeLists();
        const cells = trimmed.slice(1, -1).split("|").map((c) => c.trim());
        const isSep = cells.every((c) => /^:?-+:?$/.test(c));
        if (isSep) continue;
        if (!inTable) {
          inTable = true;
          out.push('<div class="md-table-wrap"><table class="md-table"><thead><tr>');
          out.push(cells.map((c) => `<th>${formatInline(c)}</th>`).join(""));
          out.push("</tr></thead><tbody>");
        } else {
          out.push("<tr>" + cells.map((c) => `<td>${formatInline(c)}</td>`).join("") + "</tr>");
        }
        continue;
      }
      closeTable();

      if (/^#{1,4}\s+/.test(trimmed)) {
        closeLists();
        const level = trimmed.match(/^(#{1,4})/)[1].length;
        const content = trimmed.replace(/^#{1,4}\s+/, "");
        const tag = Math.min(level + 1, 5);
        out.push(`<h${tag} class="md-h${Math.min(level, 3)}">${formatInline(content)}</h${tag}>`);
      } else if (trimmed.startsWith("> ")) {
        closeLists();
        out.push(`<blockquote class="md-quote">${formatInline(trimmed.slice(2))}</blockquote>`);
      } else if (/^\d+\.\s+/.test(trimmed)) {
        if (inList) { out.push("</ul>"); inList = false; }
        if (!inOrdered) { inOrdered = true; out.push('<ol class="md-list md-ol">'); }
        out.push(`<li>${formatInline(trimmed.replace(/^\d+\.\s+/, ""))}</li>`);
      } else if (/^[-*]\s+/.test(trimmed)) {
        if (inOrdered) { out.push("</ol>"); inOrdered = false; }
        if (!inList) { inList = true; out.push('<ul class="md-list">'); }
        out.push(`<li>${formatInline(trimmed.replace(/^[-*]\s+/, ""))}</li>`);
      } else {
        closeLists();
        out.push(`<p class="md-p">${formatInline(trimmed)}</p>`);
      }
    }
    closeCode();
    closeLists();
    closeTable();
    return out.join("\n");
  }

  function updateSidebarBadge() {
    const activeCount = jobs.filter((j) =>
      j.status === "queued" || j.status === "running" || j.status === "awaiting_approval"
    ).length;
    const badge = document.getElementById("navLiveBadge");
    if (badge) {
      badge.textContent = String(activeCount);
      badge.classList.toggle("hidden", activeCount === 0);
    }
    const statusChip = document.getElementById("mcCompanionState");
    if (statusChip) {
      if (activeCount > 0) {
        statusChip.textContent = `${activeCount} running in background`;
        statusChip.classList.add("is-working");
      } else {
        statusChip.textContent = "Standing by · Voice Ready";
        statusChip.classList.remove("is-working");
      }
    }
    const repBadge = document.getElementById("navReportsBadge");
    if (repBadge) {
      repBadge.textContent = String(reports.length);
      repBadge.classList.toggle("hidden", reports.length === 0);
    }
  }

  let lastLoadError = null;
  let lastReportsError = null;

  function renderJobs() {
    const listEl = document.getElementById("bgJobsList");
    const thinkingEl = document.getElementById("bgThinkingPanel");
    if (!listEl) return;

    updateSidebarBadge();

    if (!jobs.length) {
      if (lastLoadError) {
        listEl.innerHTML = `
          <div class="mc-empty">
            <div class="mc-empty-title">Could not load background jobs</div>
            <p class="mc-empty-sub">${esc(lastLoadError)}</p>
            <button type="button" class="btn btn-secondary btn-small" id="mcRetryJobsBtn">Retry</button>
          </div>`;
        document.getElementById("mcRetryJobsBtn")?.addEventListener("click", () => {
          loadJobs();
          loadReports();
        });
      } else {
        listEl.innerHTML = `
          <div class="mc-empty">
            <div class="mc-empty-title">No background tasks yet</div>
            <p class="mc-empty-sub">Delegate a folder review or multi-step task above, or just tell your Voice Companion to handle it in the background.</p>
          </div>`;
      }
      if (thinkingEl) {
        thinkingEl.innerHTML = `
          <div class="mc-empty compact">
            <div class="mc-empty-title">Live Thinking Stream</div>
            <p class="mc-empty-sub">When NetRunner works in the background, every step, file analyzed, and decision streams here live.</p>
          </div>`;
      }
      return;
    }

    if (!selectedJobId || !jobs.some((j) => j.id === selectedJobId)) {
      selectedJobId = jobs[0].id;
    }

    listEl.innerHTML = jobs.map((job) => {
      const total = Math.max(1, Number(job.progress_total) || 1);
      const curr = Math.max(0, Math.min(total, Number(job.progress_current) || 0));
      const pct = job.status === "completed" ? 100 : (job.progress_total ? Math.round((curr / total) * 100) : (job.status === "running" ? 12 : 0));
      const active = job.id === selectedJobId;
      const isRunning = job.status === "queued" || job.status === "running";
      const isAwaiting = job.status === "awaiting_approval";
      const statusLabel = String(job.status || "queued").replace(/_/g, " ");

      return `
        <div class="mc-job-card ${active ? "selected" : ""} status-${esc(job.status)}" data-job-id="${esc(job.id)}">
          <div class="mc-job-top">
            <span class="mc-job-title">${esc(job.title)}</span>
            <span class="mc-status-pill st-${esc(job.status)}">${esc(statusLabel)}</span>
          </div>
          <div class="mc-job-step">${esc(job.current_step || job.instruction || "")}</div>
          <div class="mc-progress-row">
            <div class="mc-progress-track"><div class="mc-progress-fill" style="width:${pct}%"></div></div>
            <span class="mc-progress-pct">${pct}%</span>
          </div>
          <div class="mc-job-meta">
            <span>${esc(fmtDate(job.created_at))}</span>
            <div class="mc-job-actions">
              ${isAwaiting ? `<button type="button" class="btn btn-primary btn-xs" data-approve-job="${esc(job.id)}">Approve</button><button type="button" class="btn btn-ghost btn-xs" data-reject-job="${esc(job.id)}">Reject</button>` : ""}
              ${isRunning ? `<button type="button" class="btn btn-ghost btn-xs" data-cancel-job="${esc(job.id)}">Cancel</button>` : ""}
              ${job.status === "completed" ? `<button type="button" class="btn btn-secondary btn-xs" data-open-report="${esc(job.id)}">Open Report</button>` : ""}
            </div>
          </div>
        </div>`;
    }).join("");

    listEl.querySelectorAll(".mc-job-card").forEach((el) => {
      el.addEventListener("click", (e) => {
        if (e.target.closest("button")) return;
        selectedJobId = el.dataset.jobId;
        renderJobs();
      });
    });
    listEl.querySelectorAll("[data-approve-job]").forEach((btn) => {
      btn.addEventListener("click", async (e) => {
        e.stopPropagation();
        await approveJob(btn.dataset.approveJob);
      });
    });
    listEl.querySelectorAll("[data-reject-job]").forEach((btn) => {
      btn.addEventListener("click", async (e) => {
        e.stopPropagation();
        await rejectJob(btn.dataset.rejectJob);
      });
    });
    listEl.querySelectorAll("[data-cancel-job]").forEach((btn) => {
      btn.addEventListener("click", async (e) => {
        e.stopPropagation();
        await cancelJob(btn.dataset.cancelJob);
      });
    });
    listEl.querySelectorAll("[data-open-report]").forEach((btn) => {
      btn.addEventListener("click", async (e) => {
        e.stopPropagation();
        selectedReportId = btn.dataset.openReport;
        await loadReports();
        if (typeof switchPage === "function") switchPage("reports");
      });
    });

    renderThinkingPanel(jobs.find((j) => j.id === selectedJobId));
  }

  function renderThinkingPanel(job) {
    const panel = document.getElementById("bgThinkingPanel");
    if (!panel || !job) return;
    const entries = Array.isArray(job.thinking) ? job.thinking : [];
    const isRunning = job.status === "queued" || job.status === "running";

    panel.innerHTML = `
      <div class="mc-think-head">
        <div>
          <div class="mc-think-kicker">LIVE THINKING TRACE</div>
          <h3 class="mc-think-title">${esc(job.title)}</h3>
        </div>
        <div class="mc-think-head-right">
          ${isRunning ? '<span class="mc-live-dot" aria-hidden="true"></span><span class="mc-live-txt">Streaming</span>' : `<span class="mc-status-pill st-${esc(job.status)}">${esc(String(job.status).replace(/_/g, " "))}</span>`}
        </div>
      </div>
      <div class="mc-think-directive">${esc(job.instruction)}</div>
      <div class="mc-think-stream">
        ${entries.length ? entries.map((e, i) => `
          <div class="mc-think-step ${isRunning && i === entries.length - 1 ? "is-current" : ""}">
            <span class="mc-think-dot phase-${esc(e.phase || "info")}"></span>
            <div class="mc-think-body">
              <div class="mc-think-line">
                <span class="mc-think-phase">${esc(e.phase || "step")}</span>
                <span class="mc-think-ts">${esc(fmtTime(e.ts))}</span>
              </div>
              <div class="mc-think-msg">${esc(e.message || "")}</div>
              ${e.detail ? `<div class="mc-think-detail">${esc(e.detail)}</div>` : ""}
            </div>
          </div>`).join("") : '<div class="mc-empty-sub">Waiting for first step…</div>'}
      </div>
      ${job.status === "awaiting_approval" ? `
        <div class="mc-think-footer">
          <button type="button" class="btn btn-primary btn-small" id="thinkApproveBtn">Approve &amp; Execute</button>
          <button type="button" class="btn btn-secondary btn-small" id="thinkRejectBtn">Reject</button>
        </div>` : ""}
      ${job.status === "completed" ? `
        <div class="mc-think-footer">
          <button type="button" class="btn btn-primary btn-small" id="thinkOpenReportBtn">View Final Report</button>
          ${job.report_path ? `<span class="mc-path-chip" title="${esc(job.report_path)}">${esc(job.report_path)}</span>` : ""}
        </div>` : ""}
      ${job.error ? `<div class="mc-think-error">${esc(job.error)}</div>` : ""}
    `;

    const approveBtn = document.getElementById("thinkApproveBtn");
    if (approveBtn) approveBtn.onclick = () => approveJob(job.id);
    const rejectBtn = document.getElementById("thinkRejectBtn");
    if (rejectBtn) rejectBtn.onclick = () => rejectJob(job.id);

    const openBtn = document.getElementById("thinkOpenReportBtn");
    if (openBtn) {
      openBtn.onclick = async () => {
        selectedReportId = job.id;
        await loadReports();
        if (typeof switchPage === "function") switchPage("reports");
      };
    }

    const stream = panel.querySelector(".mc-think-stream");
    if (stream && isRunning) {
      stream.scrollTop = stream.scrollHeight;
    }
  }

  function renderReports() {
    const listEl = document.getElementById("reportsList");
    const viewerEl = document.getElementById("reportViewer");
    if (!listEl || !viewerEl) return;

    updateSidebarBadge();

    if (!reports.length) {
      listEl.innerHTML = lastReportsError
        ? `<div class="mc-empty compact"><div class="mc-empty-title">Could not load reports</div><p class="mc-empty-sub">${esc(lastReportsError)}</p></div>`
        : `<div class="mc-empty compact"><div class="mc-empty-title">No reports yet</div><p class="mc-empty-sub">Delegate a folder summary task to generate your first report.</p></div>`;
      viewerEl.innerHTML = `<div class="mc-empty"><div class="mc-empty-title">Report Reader</div><p class="mc-empty-sub">Select a generated report on the left to read its executive summary and per-document breakdown.</p></div>`;
      return;
    }

    if (!selectedReportId || !reports.some((r) => r.id === selectedReportId)) {
      selectedReportId = reports[0].id;
    }

    listEl.innerHTML = reports.map((rep) => `
      <button type="button" class="mc-report-item ${rep.id === selectedReportId ? "selected" : ""}" data-report-id="${esc(rep.id)}">
        <div class="mc-report-item-title">${esc(rep.title)}</div>
        <div class="mc-report-item-meta">${esc(fmtDate(rep.completed_at || rep.created_at))}${rep.item_count ? ` · ${rep.item_count} docs` : ""}</div>
      </button>
    `).join("");

    listEl.querySelectorAll("[data-report-id]").forEach((btn) => {
      btn.addEventListener("click", () => {
        selectedReportId = btn.dataset.reportId;
        renderReports();
      });
    });

    const active = reports.find((r) => r.id === selectedReportId);
    if (!active) return;

    viewerEl.innerHTML = `
      <div class="mc-report-head">
        <div>
          <h3 class="mc-report-title">${esc(active.title)}</h3>
          <div class="mc-report-meta">
            <span>${esc(fmtDate(active.completed_at || active.created_at))}</span>
            ${active.report_path ? `<span class="mc-path-chip" title="${esc(active.report_path)}">${esc(active.report_path)}</span>` : ""}
          </div>
        </div>
        <div class="mc-report-actions">
          <button type="button" class="btn btn-secondary btn-small" id="copyReportMdBtn">Copy Markdown</button>
        </div>
      </div>
      <article class="mc-report-body">${renderSafeMarkdown(active.report_markdown || "")}</article>
    `;

    const copyBtn = document.getElementById("copyReportMdBtn");
    if (copyBtn) {
      copyBtn.onclick = async () => {
        try {
          await navigator.clipboard.writeText(active.report_markdown || "");
          if (typeof showToast === "function") showToast("Report copied to clipboard", "success");
        } catch {}
      };
    }
  }

  async function loadJobs() {
    try {
      const res = await fetch(`${API_BASE}/api/background/jobs`);
      if (!res.ok) {
        lastLoadError = res.status === 401 ? "Authentication required to view jobs." : `Server returned HTTP ${res.status}.`;
        renderJobs();
        return;
      }
      const data = await res.json();
      lastLoadError = null;
      jobs = Array.isArray(data.jobs) ? data.jobs : [];
      renderJobs();
    } catch {
      lastLoadError = "Cannot reach NetRunner backend.";
      renderJobs();
    }
  }

  async function loadReports() {
    try {
      const res = await fetch(`${API_BASE}/api/background/reports`);
      if (!res.ok) {
        lastReportsError = res.status === 401 ? "Authentication required." : `Server returned HTTP ${res.status}.`;
        renderReports();
        return;
      }
      const data = await res.json();
      lastReportsError = null;
      reports = Array.isArray(data.reports) ? data.reports : [];
      renderReports();
    } catch {
      lastReportsError = "Cannot reach NetRunner backend.";
      renderReports();
    }
  }

  async function approveJob(jobId) {
    try {
      const res = await fetch(`${API_BASE}/api/approve`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ task_id: jobId }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        if (typeof showToast === "function") showToast(data.detail || "Approval failed", "error");
      } else {
        if (typeof showToast === "function") showToast("Approved — running task", "success");
      }
      await loadJobs();
      await loadReports();
    } catch {
      if (typeof showToast === "function") showToast("Backend offline", "error");
    }
  }

  async function rejectJob(jobId) {
    try {
      const res = await fetch(`${API_BASE}/api/reject/${encodeURIComponent(jobId)}`, { method: "POST" });
      if (res.ok && typeof showToast === "function") showToast("Task rejected", "info");
      await loadJobs();
    } catch {
      if (typeof showToast === "function") showToast("Backend offline", "error");
    }
  }

  async function delegateTask(instruction, folderPath = "", goBackground = false) {
    const clean = (instruction || "").trim();
    if (!clean) {
      if (typeof showToast === "function") showToast("Enter a task to delegate first.", "error");
      return null;
    }
    try {
      const res = await fetch(`${API_BASE}/api/background/delegate`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          instruction: clean,
          folder_path: (folderPath || "").trim() || null,
          save_report: true,
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        if (typeof showToast === "function") showToast(data.detail || "Failed to delegate task", "error");
        return null;
      }
      const job = data.job;
      if (job) {
        jobs = [job, ...jobs.filter((j) => j.id !== job.id)];
        selectedJobId = job.id;
        renderJobs();
      }
      if (typeof showToast === "function") showToast("Task delegated to background", "success");
      if (goBackground && window.aegisDesktop?.sendToBackground) {
        window.aegisDesktop.sendToBackground();
      }
      return job;
    } catch {
      if (typeof showToast === "function") showToast("Backend offline", "error");
      return null;
    }
  }

  async function cancelJob(jobId) {
    try {
      await fetch(`${API_BASE}/api/background/jobs/${encodeURIComponent(jobId)}/cancel`, { method: "POST" });
      await loadJobs();
    } catch {}
  }

  async function connectWs() {
    if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) return;
    try {
      const url = await window.aegisWsUrl("/ws?client=mission");
      const sock = new WebSocket(url);
      ws = sock;
      sock.onmessage = (ev) => {
        let msg;
        try { msg = JSON.parse(ev.data); } catch { return; }
        handleEvent(msg);
      };
      sock.onclose = () => {
        ws = null;
        clearTimeout(reconnectTimer);
        reconnectTimer = setTimeout(connectWs, 2500);
      };
    } catch {}
  }

  function handleEvent(msg) {
    const t = msg.type;
    if (t === "bg_job_created" && msg.job) {
      jobs = [msg.job, ...jobs.filter((j) => j.id !== msg.job.id)];
      if (!selectedJobId) selectedJobId = msg.job.id;
      renderJobs();
    } else if (t === "bg_job_thinking") {
      const job = jobs.find((j) => j.id === msg.job_id);
      if (!job) {
        loadJobs();
        return;
      }
      if (!Array.isArray(job.thinking)) job.thinking = [];
      if (msg.entry) job.thinking.push(msg.entry);
      if (msg.status) job.status = msg.status;
      if (msg.progress_current != null) job.progress_current = msg.progress_current;
      if (msg.progress_total != null) job.progress_total = msg.progress_total;
      if (msg.current_step) job.current_step = msg.current_step;
      renderJobs();
    } else if (t === "bg_job_progress") {
      const job = jobs.find((j) => j.id === msg.job_id);
      if (job) {
        job.status = "running";
        job.progress_current = msg.progress_current ?? job.progress_current;
        job.progress_total = msg.progress_total ?? job.progress_total;
        job.current_step = msg.current_step || job.current_step;
        renderJobs();
      }
    } else if (t === "bg_job_completed" || t === "bg_job_failed" || t === "bg_job_cancelled") {
      loadJobs();
      loadReports();
    }
  }

  function bindUi() {
    const form = document.getElementById("mcDelegateForm");
    if (form) {
      form.addEventListener("submit", async (e) => {
        e.preventDefault();
        const instrEl = document.getElementById("mcDelegateInput");
        const folderEl = document.getElementById("mcDelegateFolder");
        const job = await delegateTask(instrEl?.value || "", folderEl?.value || "", autoBackgroundOnDelegate);
        if (job && instrEl) instrEl.value = "";
      });
    }

    document.getElementById("mcAutoBgToggle")?.addEventListener("change", (e) => {
      autoBackgroundOnDelegate = Boolean(e.target.checked);
    });

    document.getElementById("mcPickFolderBtn")?.addEventListener("click", async () => {
      if (window.aegisDesktop?.pickFolder) {
        const picked = await window.aegisDesktop.pickFolder("Select folder for background analysis");
        const input = document.getElementById("mcDelegateFolder");
        if (picked && input) input.value = picked;
      } else {
        document.getElementById("mcDelegateFolder")?.focus();
      }
    });

    document.querySelectorAll("[data-mc-preset]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const instrEl = document.getElementById("mcDelegateInput");
        const folderEl = document.getElementById("mcDelegateFolder");
        if (instrEl) instrEl.value = btn.dataset.mcPreset || "";
        if (btn.dataset.mcFolder && folderEl) folderEl.value = btn.dataset.mcFolder;
        instrEl?.focus();
      });
    });

    document.getElementById("mcTalkBtn")?.addEventListener("click", () => {
      if (window.aegisDesktop?.enterCompanion) {
        window.aegisDesktop.enterCompanion();
      } else {
        window.open("/companion.html", "aegis_companion", "width=424,height=76");
      }
    });

    document.getElementById("mcBgOrbBtn")?.addEventListener("click", () => {
      if (window.aegisDesktop?.sendToBackground) {
        window.aegisDesktop.sendToBackground();
      } else {
        window.open("/companion.html", "aegis_companion", "width=82,height=82");
      }
    });

    document.getElementById("mcRefreshBtn")?.addEventListener("click", () => {
      loadJobs();
      loadReports();
    });

    document.getElementById("reportsRefreshBtn")?.addEventListener("click", loadReports);
  }

  function init() {
    if (initialized) return;
    initialized = true;
    bindUi();
    loadJobs();
    loadReports();
    connectWs();
  }

  return {
    init,
    loadJobs,
    loadReports,
    delegateTask,
    cancelJob,
  };
})();

document.addEventListener("DOMContentLoaded", () => {
  BackgroundMission.init();
});
