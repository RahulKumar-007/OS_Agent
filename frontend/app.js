/**
 * FileAgent — Frontend Application
 * Connects to FastAPI backend via REST + WebSocket
 */

let ws = null;
let currentTaskId = null;
let currentPlan = null;
let permissionMode = "allow_safe";
let mediaRecorder = null;
let audioChunks = [];
const prefersReducedMotion = window.matchMedia(
  "(prefers-reduced-motion: reduce)",
).matches;

// ─── Sidebar toggle ───────────────────────────────────────────
const sidebarToggleBtn = document.getElementById("sidebarToggle");
if (sidebarToggleBtn) {
  sidebarToggleBtn.addEventListener("click", () => {
    document.getElementById("sidebar").classList.toggle("collapsed");
    document.getElementById("sidebar").classList.toggle("open");
  });
}

// ─── Native Desktop Bridge Wiring (GTK / WebKit2) ─────────────
function initDesktopChrome() {
  const titlebar = document.getElementById("appTitlebar");
  if (titlebar) {
    titlebar.addEventListener("mousedown", (e) => {
      if (e.button !== 0) return;
      if (e.target.closest("button, input, select, a, .cmd-trigger")) return;
      window.aegisDesktop?.startDrag();
    });
    titlebar.addEventListener("dblclick", (e) => {
      if (e.target.closest("button, input, select, a, .cmd-trigger")) return;
      window.aegisDesktop?.toggleMaximize();
    });
  }
  document.getElementById("winMinBtn")?.addEventListener("click", () => window.aegisDesktop?.minimize());
  document.getElementById("winMaxBtn")?.addEventListener("click", () => window.aegisDesktop?.toggleMaximize());
  document.getElementById("winCloseBtn")?.addEventListener("click", () => window.aegisDesktop?.close());
}
initDesktopChrome();

async function pickPathInto(inputId, isFolder = true) {
  if (!window.aegisDesktop) return;
  const chosen = isFolder
    ? await window.aegisDesktop.pickFolder("Select Folder")
    : await window.aegisDesktop.pickFile("Select File");
  if (chosen) {
    const el = document.getElementById(inputId);
    if (el) el.value = chosen;
  }
}

function openExternalUrl(url) {
  if (!url) return;
  if (window.aegisDesktop?.openExternal) {
    window.aegisDesktop.openExternal(url);
  } else {
    window.open(url, "_blank", "noopener");
  }
}

// ─── Command Palette (Ctrl+K) ─────────────────────────────────
const CMD_ITEMS = [
  { label: "Live Thinking & Background", hint: "View", action: () => switchPage("live") },
  { label: "Final Reports", hint: "View", action: () => switchPage("reports") },
  { label: "Command Workspace", hint: "View", action: () => switchPage("chat") },
  { label: "File Explorer", hint: "View", action: () => switchPage("explorer") },
  { label: "Go to Background Orb", hint: "Action", action: () => window.aegisDesktop?.sendToBackground?.() },
  { label: "Open Voice Companion", hint: "Action", action: () => window.aegisDesktop?.enterCompanion?.() },
  { label: "Knowledge Base", hint: "View", action: () => switchPage("knowledge") },
  { label: "Web Intelligence", hint: "View", action: () => switchPage("webintel") },
  { label: "System Monitor", hint: "View", action: () => switchPage("system") },
  { label: "Interactive Terminal", hint: "View", action: () => switchPage("terminal") },
  { label: "Task Scheduler", hint: "View", action: () => switchPage("scheduler") },
  { label: "Desktop Control", hint: "View", action: () => switchPage("desktop") },
  { label: "Plugins & Dev Tools", hint: "View", action: () => switchPage("plugins") },
  { label: "Voice & Audio", hint: "View", action: () => switchPage("voice") },
  { label: "Task History", hint: "View", action: () => switchPage("history") },
  { label: "Permissions", hint: "View", action: () => switchPage("permissions") },
  { label: "Settings", hint: "View", action: () => switchPage("settings") },
  { label: "New Command Thread", hint: "Action", action: () => { switchPage("chat"); Alpine.store("chat")?.newSession(); } },
  { label: "Capture Full Screenshot", hint: "Action", action: () => { switchPage("desktop"); desktopScreenshot(); } },
  { label: "Rebuild Filesystem Index", hint: "Action", action: () => SystemMonitor.rebuildIndex() },
  { label: "Export Full Backup (.zip)", hint: "Action", action: () => { window.location.href = window.aegisAuthUrl(`${API_BASE}/api/export?format=zip`); } },
];
let cmdSelectedIndex = 0;
let cmdCloseTimer = null;

function switchPage(page) {
  const nav = document.getElementById(`nav-${page}`);
  if (nav) {
    const details = nav.closest("details");
    if (details) details.open = true;
    nav.click();
  }
}

window.aegisDesktop?.onNavigateView?.((view) => {
  if (typeof view === "string" && view) switchPage(view);
});

function openCommandPalette() {
  const modal = document.getElementById("cmdPaletteModal");
  const input = document.getElementById("cmdPaletteInput");
  if (!modal || !input) return;
  if (cmdCloseTimer) {
    clearTimeout(cmdCloseTimer);
    cmdCloseTimer = null;
  }
  modal.classList.remove("closing");
  modal.style.display = "flex";
  input.value = "";
  cmdSelectedIndex = 0;
  renderCommandPalette("");
  setTimeout(() => input.focus(), 20);
}

function closeCommandPalette() {
  const modal = document.getElementById("cmdPaletteModal");
  if (!modal || modal.style.display === "none") return;
  if (prefersReducedMotion) {
    modal.classList.remove("closing");
    modal.style.display = "none";
    return;
  }
  modal.classList.add("closing");
  if (cmdCloseTimer) clearTimeout(cmdCloseTimer);
  cmdCloseTimer = setTimeout(() => {
    modal.classList.remove("closing");
    modal.style.display = "none";
    cmdCloseTimer = null;
  }, 150);
}

function getFilteredCmdItems(query) {
  const q = (query || "").trim().toLowerCase();
  const matches = q
    ? CMD_ITEMS.filter((it) => it.label.toLowerCase().includes(q) || it.hint.toLowerCase().includes(q))
    : CMD_ITEMS;
  if (q) {
    matches.push({
      label: `Ask NetRunner: "${query.trim()}"`,
      hint: "Prompt",
      action: () => {
        switchPage("chat");
        const chatEl = document.getElementById("chatInput");
        if (chatEl) {
          chatEl.value = query.trim();
          Alpine.store("chat")?.send();
        }
      },
    });
  }
  return matches;
}

function renderCommandPalette(query) {
  const list = document.getElementById("cmdPaletteResults");
  if (!list) return;
  const items = getFilteredCmdItems(query);
  cmdSelectedIndex = Math.max(0, Math.min(cmdSelectedIndex, items.length - 1));
  list.innerHTML = items.map((it, idx) => `
    <div class="cmd-item ${idx === cmdSelectedIndex ? "selected" : ""}" data-idx="${idx}">
      <span>${escapeHtml(it.label)}</span>
      <span class="cmd-item-hint">${escapeHtml(it.hint)}</span>
    </div>
  `).join("");
  list.querySelectorAll(".cmd-item").forEach((el) => {
    el.addEventListener("click", () => {
      const i = parseInt(el.dataset.idx, 10);
      closeCommandPalette();
      items[i]?.action();
    });
  });
  const selectedEl = list.querySelector(".cmd-item.selected");
  selectedEl?.scrollIntoView({
    block: "nearest",
    behavior: prefersReducedMotion ? "auto" : "smooth",
  });
}

document.getElementById("cmdPaletteBtn")?.addEventListener("click", openCommandPalette);
document.getElementById("cmdPaletteInput")?.addEventListener("input", (e) => {
  cmdSelectedIndex = 0;
  renderCommandPalette(e.target.value);
});
document.getElementById("cmdPaletteInput")?.addEventListener("keydown", (e) => {
  const items = getFilteredCmdItems(e.target.value);
  if (e.key === "ArrowDown") {
    e.preventDefault();
    cmdSelectedIndex = (cmdSelectedIndex + 1) % Math.max(items.length, 1);
    renderCommandPalette(e.target.value);
  } else if (e.key === "ArrowUp") {
    e.preventDefault();
    cmdSelectedIndex = (cmdSelectedIndex - 1 + Math.max(items.length, 1)) % Math.max(items.length, 1);
    renderCommandPalette(e.target.value);
  } else if (e.key === "Enter") {
    e.preventDefault();
    const chosen = items[cmdSelectedIndex];
    closeCommandPalette();
    chosen?.action();
  } else if (e.key === "Escape") {
    closeCommandPalette();
  }
});

// ─── AI Presence State ──────────────────────
const STATUS_LABELS = {
  idle: "SYSTEM READY",
  thinking: "ANALYZING REQUEST",
  listening: "LISTENING",
  speaking: "RESPONDING",
  executing: "EXECUTING PLAN",
};

function setAiState(state) {
  const aiCore = document.getElementById("aiCore");
  const strip = document.getElementById("consoleStatusStrip");
  const stripText = document.getElementById("consoleStatusText");
  const heroStatus = document.getElementById("heroStatus");
  const normalized = STATUS_LABELS[state] ? state : "idle";

  document.body.classList.remove("ai-idle", "ai-thinking", "ai-listening", "ai-speaking", "ai-executing");
  document.body.classList.add(`ai-${normalized}`);

  [aiCore, strip].forEach((el) => {
    if (!el) return;
    el.classList.remove("thinking", "listening", "speaking", "executing");
    if (normalized !== "idle") el.classList.add(normalized);
  });

  const label = STATUS_LABELS[normalized] || STATUS_LABELS.idle;
  if (stripText) stripText.textContent = label;
  if (heroStatus) {
    const span = heroStatus.querySelector("span:last-child");
    if (span) span.textContent = `${label} — NETRUNNER ONLINE`;
  }
}

// ─── Smooth Auto-Scroll on Chat Feed ─────────────────────────
function initSmoothChatScroll() {
  const container = document.getElementById("chatMessages");
  if (!container) return;
  let stickToBottom = true;
  let scrollRaf = null;

  container.addEventListener("scroll", () => {
    const distFromBottom = container.scrollHeight - container.scrollTop - container.clientHeight;
    stickToBottom = distFromBottom < 140;
  }, { passive: true });

  const scheduleScroll = (force = false) => {
    if (!force && !stickToBottom) return;
    if (scrollRaf) cancelAnimationFrame(scrollRaf);
    scrollRaf = requestAnimationFrame(() => {
      scrollRaf = null;
      container.scrollTo({
        top: container.scrollHeight,
        behavior: prefersReducedMotion ? "auto" : "smooth",
      });
    });
  };

  const observer = new MutationObserver((mutations) => {
    const hasNewRow = mutations.some((m) =>
      Array.from(m.addedNodes).some((n) => n.nodeType === 1 && (n.classList?.contains("msg-row") || n.classList?.contains("thinking-block") || n.classList?.contains("report-card"))),
    );
    if (hasNewRow) stickToBottom = true;
    scheduleScroll(hasNewRow);
  });
  observer.observe(container, { childList: true, subtree: true, characterData: true });
}
initSmoothChatScroll();

// ─── Page Navigation + Module Lifecycle ───
document.querySelectorAll(".nav-item").forEach((btn) => {
  btn.addEventListener("click", () => {
    const page = btn.dataset.page;
    document
      .querySelectorAll(".nav-item")
      .forEach((b) => b.classList.remove("active"));
    document
      .querySelectorAll(".page")
      .forEach((p) => p.classList.remove("active"));
    btn.classList.add("active");
    document.getElementById(`page-${page}`).classList.add("active");
    if (page === "history") loadHistory();
    if (page === "settings") loadSettings();
    if (page === "permissions") loadPermissions();
    if (page === "live" && typeof BackgroundMission !== "undefined") BackgroundMission.loadJobs();
    if (page === "reports" && typeof BackgroundMission !== "undefined") BackgroundMission.loadReports();
    // Module lifecycle — triggered after modules are defined below
    if (typeof SystemMonitor !== "undefined") {
      if (page === "system") SystemMonitor.start();
      else SystemMonitor.stop();
    }
    if (page === "terminal" && typeof TerminalModule !== "undefined") TerminalModule.init();
  });
});

// ─── Permission Mode ────────────────────────────
const permissionDropdown = document.getElementById("permissionMode");
if (permissionDropdown) {
  permissionDropdown.addEventListener("change", (e) => {
    permissionMode = e.target.value;
    window.aegisDesktop?.syncSharedState?.({ permissionMode });
    console.log("Permission mode:", permissionMode);
  });
}

function applySharedPermissionMode(mode) {
  if (!mode || typeof mode !== "string") return;
  permissionMode = mode;
  if (permissionDropdown && permissionDropdown.value !== mode) {
    permissionDropdown.value = mode;
  }
}

window.aegisDesktop?.getSharedState?.().then((st) => {
  if (st?.permissionMode) applySharedPermissionMode(st.permissionMode);
}).catch(() => {});

window.aegisDesktop?.onSharedState?.((st) => {
  if (st?.permissionMode) applySharedPermissionMode(st.permissionMode);
});

// ─── Voice Input ────────────────────────────────
const voiceBtn = document.getElementById("voiceBtn");
let isRecording = false;

voiceBtn.addEventListener("click", async () => {
  if (!isRecording) {
    startVoiceRecognition();
  } else {
    stopVoiceRecognition();
  }
});

let recognition = null;

function startVoiceRecognition() {
  const SpeechRecognition =
    window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SpeechRecognition) {
    alert("Speech recognition not supported. Use Chrome/Edge.");
    return;
  }

  recognition = new SpeechRecognition();
  recognition.continuous = true;
  recognition.interimResults = true;
  recognition.lang = "en-US";

  recognition.onstart = () => {
    isRecording = true;
    voiceBtn.classList.add("recording");
    chatInput.placeholder = "🎤 Listening...";
    setAiState("listening");
  };

  recognition.onresult = (event) => {
    let transcript = "";
    for (let i = event.resultIndex; i < event.results.length; i++) {
      transcript += event.results[i][0].transcript;
    }
    chatInput.value = transcript;
  };

  recognition.onerror = (event) => {
    console.error("Speech recognition error:", event.error);
    stopVoiceRecognition();
  };

  recognition.onend = () => {
    stopVoiceRecognition();
  };

  recognition.start();
}

function stopVoiceRecognition() {
  if (recognition) {
    recognition.stop();
    recognition = null;
  }
  isRecording = false;
  voiceBtn.classList.remove("recording");
  chatInput.placeholder = "Enter command or natural language directive...";
  setAiState("idle");
}

async function openFile(path) {
  try {
    const response = await fetch(`${API_BASE}/api/open?path=${encodeURIComponent(path)}`, {
      method: "POST",
    });
    const result = await response.json();
    if (!response.ok) {
      alert(`Error opening file: ${result.detail || result.message}`);
    } else {
      console.log(`Opened: ${path}`);
    }
  } catch (error) {
    console.error("Error opening file:", error);
    alert("Failed to open file.");
  }
}

function renderStepData(tool, data) {
  // Unwrap {results: [...]} wrappers returned by advanced_search, search_files, etc.
  if (data && typeof data === "object" && !Array.isArray(data) && Array.isArray(data.results)) {
    data = data.results;
  }

  // File listing (list_directory, search_files)
  if (Array.isArray(data) && data.length > 0 && data[0].path) {
    const maxShow = 50;
    const items = data.slice(0, maxShow);
    let rows = items
      .map((f) => {
        const icon = f.is_dir ? "📁" : getFileIcon(f.name || f.path);
        const size = f.is_dir ? "—" : formatSize(f.size);
        const name = escapeHtml(f.name || f.path.split("/").pop());
        const modified = f.modified
          ? new Date(f.modified).toLocaleDateString()
          : "—";
        const safePath = escapeAttr(f.path || "");
        const safeAttrName = escapeAttr(f.name || f.path.split("/").pop());
        return `<tr class="step-file-row" data-open-file="${safePath}" style="cursor: pointer;" title="Click to open ${safeAttrName}"><td>${icon} ${name}</td><td>${size}</td><td>${modified}</td></tr>`;
      })
      .join("");

    let overflow = "";
    if (data.length > maxShow) {
      overflow = `<div class="results-overflow">...and ${data.length - maxShow} more items</div>`;
    }

    return `
            <div class="results-table-wrap">
                <table class="results-table">
                    <thead><tr><th>Name</th><th>Size</th><th>Modified</th></tr></thead>
                    <tbody>${rows}</tbody>
                </table>
                ${overflow}
            </div>`;
  }

  // Screenshot image
  if (data.image_base64) {
    const cleanB64 = safeBase64(data.image_base64);
    if (cleanB64) {
      return `
            <div class="results-image"><img src="data:image/png;base64,${cleanB64}" alt="${escapeAttr(data.name || "image")}" /></div>`;
    }
  }

  // Primary extracted text (ocr_image, extract_document_text, read_file_content,
  // describe_image, summarize_document, web_scrape, docker_logs, terminal, git_diff, ...)
  const PRIMARY_TEXT_KEYS = [
    "text", "content", "description", "summary", "explanation", "comparison",
    "stdout", "output", "logs", "diff", "transcript", "body",
  ];
  const textKey = PRIMARY_TEXT_KEYS.find((k) => typeof data[k] === "string" && data[k]);
  if (textKey) {
    const meta = [];
    if (data.name) meta.push(`📄 ${escapeHtml(data.name)}`);
    if (data.confidence != null) meta.push(`confidence: ${data.confidence}%`);
    if (data.text_length != null) meta.push(`${data.text_length} chars`);
    if (data.word_count != null) meta.push(`${data.word_count} words`);
    const metaLine = meta.length
      ? `<div class="results-meta">${meta.join(" · ")}</div>`
      : "";
    const rest = renderGenericTree(data, { skip: new Set([textKey, "name", "confidence", "text_length", "word_count"]) });
    return `
            <div class="results-text-box"><pre>${escapeHtml(data[textKey])}</pre></div>
            ${metaLine}
            ${rest}`;
  }

  // Duplicate detection results
  if (data.duplicate_groups) {
    if (data.duplicate_groups.length === 0) {
      return `<div class="results-message">✨ No duplicates found!</div>`;
    }
    let groups = data.duplicate_groups
      .map((g) => {
        const files = g.files
          .map(
            (f) =>
              `<div class="dup-file">${escapeHtml(f.split("/").pop())}</div>`,
          )
          .join("");
        return `
                <div class="dup-group">
                    <div class="dup-header">${g.count} copies · ${formatSize(g.wasted_bytes)} wasted</div>
                    ${files}
                </div>`;
      })
      .join("");
    return `
            <div class="results-duplicates">
                <div class="dup-summary">Found ${data.total_groups} duplicate groups · ${formatSize(data.total_wasted_bytes)} total wasted</div>
                ${groups}
            </div>`;
  }

  // File metadata
  if (data.path && typeof data.permissions === "string") {
    return `
            <div class="results-metadata">
                <div><strong>Path:</strong> ${escapeHtml(data.path)}</div>
                <div><strong>Size:</strong> ${formatSize(data.size)}</div>
                <div><strong>Type:</strong> ${escapeHtml(data.extension || "Unknown")}</div>
                <div><strong>Permissions:</strong> <code>${escapeHtml(data.permissions)}</code></div>
                <div><strong>Modified:</strong> ${new Date(data.modified).toLocaleString()}</div>
            </div>`;
  }

  // Hash result
  if (data.hash) {
    return `<div class="results-message">SHA-256: <code>${escapeHtml(data.hash)}</code></div>`;
  }

  // Generic: show as message if it's simple
  if (typeof data === "string") {
    return `<div class="results-message">${escapeHtml(data)}</div>`;
  }

  // Generic structured fallback — renders any remaining object/array so no
  // tool output is ever silently dropped (git, docker, sqlite, processes, ...).
  const tree = renderGenericTree(data);
  if (tree) {
    return `<div class="results-text-box"><div class="gen-tree">${tree}</div></div>`;
  }

  return "";
}

// Recursively render arbitrary tool data as escaped key/value rows.
function renderGenericTree(data, opts = {}, depth = 0) {
  if (depth > 5) return `<span class="gen-muted">…</span>`;
  const skip = opts.skip || new Set();

  if (data == null) return `<span class="gen-muted">(empty)</span>`;
  if (typeof data === "string") return escapeHtml(data);
  if (typeof data === "number" || typeof data === "boolean") return escapeHtml(String(data));

  if (Array.isArray(data)) {
    if (data.length === 0) return `<span class="gen-muted">(empty)</span>`;
    return data
      .map((item, i) => `<div class="gen-item">${renderGenericTree(item, opts, depth + 1)}</div>`)
      .join("");
  }

  return Object.entries(data)
    .filter(([k]) => !skip.has(k))
    .map(([k, v]) => {
      const isObj = v && typeof v === "object";
      const val = isObj
        ? `<div class="gen-nested">${renderGenericTree(v, opts, depth + 1)}</div>`
        : `<span class="gen-val">${renderGenericTree(v, opts, depth + 1)}</span>`;
      return `<div class="gen-row"><span class="gen-key">${escapeHtml(k)}</span>${val}</div>`;
    })
    .join("");
}

// ─── History ────────────────────────────────────
async function loadHistory() {
  const list = document.getElementById("historyList");
  try {
    const res = await fetch(`${API_BASE}/api/tasks`);
    if (!res.ok) throw new Error("Failed to load");
    const data = await res.json();

    if (!data.tasks || data.tasks.length === 0) {
      list.innerHTML = `<div class="empty-state">
                <svg width="48" height="48" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5"><circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/></svg>
                <p>No tasks yet. Start chatting to create your first task!</p>
            </div>`;
      return;
    }

    list.innerHTML = data.tasks
      .map(
        (task) => `
            <div class="history-item" data-task-id="${escapeAttr(task.id)}">
                <div class="history-info">
                    <div class="history-input">${escapeHtml(task.user_input)}</div>
                    <div class="history-meta">${escapeHtml(task.goal || "")} · ${new Date(task.created_at).toLocaleString()}</div>
                </div>
                <span class="history-status ${escapeAttr(task.status)}">${escapeHtml((task.status || "").replace(/_/g, " "))}</span>
            </div>
        `,
      )
      .join("");
    list.querySelectorAll(".history-item").forEach((el) => {
      el.addEventListener("click", () => viewTask(el.dataset.taskId));
    });
  } catch (err) {
    list.innerHTML = `<div class="empty-state"><p>Cannot load history. Is the backend running?</p></div>`;
  }
}

async function viewTask(taskId) {
  // Switch to chat and show task details
  document
    .querySelectorAll(".nav-item")
    .forEach((b) => b.classList.remove("active"));
  document
    .querySelectorAll(".page")
    .forEach((p) => p.classList.remove("active"));
  document.getElementById("nav-chat").classList.add("active");
  document.getElementById("page-chat").classList.add("active");

  try {
    const res = await fetch(`${API_BASE}/api/tasks/${taskId}`);
    const task = await res.json();
    Alpine.store("chat").showTask(task);
  } catch (err) {
    Alpine.store("chat").showTask({ user_input: "", id: taskId });
  }
}

// ─── Settings ───────────────────────────────────
async function loadSettings() {
  try {
    const res = await fetch(`${API_BASE}/api/settings/llm`);
    if (res.ok) {
      const config = await res.json();

      document.getElementById("llmProvider").value =
        config.provider || "lmstudio";
      document.getElementById("llmBaseUrl").value = config.base_url || "";
      const modelEl = document.getElementById("llmModel");
      if (modelEl) {
        modelEl.value = config.auto_detect ? "" : (config.model || "");
        modelEl.placeholder = config.provider === "lmstudio"
          ? "Auto-detect loaded model from LM Studio"
          : "Auto-detect active model";
      }
      const fastEl = document.getElementById("llmFastModel");
      if (fastEl) fastEl.value = config.fast_model || "";
      const visEl = document.getElementById("llmVisionModel");
      if (visEl) visEl.value = config.vision_model || "";
      document.getElementById("llmTemp").value = config.temperature ?? 0.3;
      document.getElementById("tempValue").textContent =
        config.temperature ?? 0.3;
      document.getElementById("llmMaxTokens").value = config.max_tokens || 4096;
    } else if (res.status === 401) {
      showToast("Backend API token mismatch (401 Unauthorized)", "error");
    }
  } catch (err) {
    // Backend not available
  }

  try {
    const dres = await fetch(`${API_BASE}/api/desktop/settings`);
    if (dres.ok) {
      const dcfg = await dres.json();
      const spdEl = document.getElementById("skydiveCursorSpeed");
      if (spdEl && dcfg.cursor_speed) spdEl.value = dcfg.cursor_speed;
    }
  } catch {}

  checkLlmHealth();
  loadMemories();
  loadToolsToggleList();
  loadCompanionVoiceSettings();
}

async function loadToolsToggleList() {
  const container = document.getElementById("toolsToggleList");
  if (!container) return;
  try {
    const res = await fetch(`${API_BASE}/api/tools?include_disabled=true`);
    if (!res.ok) {
      container.innerHTML = `<p class="muted">${res.status === 401 ? "Unauthorized (401) — backend API token mismatch." : `Unable to load tools (HTTP ${res.status}).`}</p>`;
      return;
    }
    const data = await res.json();
    const tools = data.tools || [];
    if (!tools.length) {
      container.innerHTML = `<p class="muted">No tools registered.</p>`;
      return;
    }
    container.innerHTML = tools.map((t) => `
      <label class="tool-toggle-row" title="${escapeAttr(t.description || "")}">
        <span><strong>${escapeHtml(t.name)}</strong></span>
        <input type="checkbox" ${t.enabled !== false ? "checked" : ""} data-tool-name="${escapeAttr(t.name)}">
      </label>
    `).join("");
    container.querySelectorAll("input[data-tool-name]").forEach((cb) => {
      cb.addEventListener("change", () => toggleToolEnabled(cb.dataset.toolName, cb.checked));
    });
  } catch {
    container.innerHTML = `<p class="muted">Backend offline — cannot load tools.</p>`;
  }
}

async function toggleToolEnabled(name, enabled) {
  try {
    const res = await fetch(`${API_BASE}/api/tools/${encodeURIComponent(name)}/toggle`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ enabled }),
    });
    if (res.ok) {
      showToast(`${name} ${enabled ? "enabled" : "disabled"}`);
      loadSystemStatus();
    } else {
      showToast("Failed to toggle tool", "error");
    }
  } catch {
    showToast("Backend offline", "error");
  }
}

document.getElementById("llmTemp").addEventListener("input", (e) => {
  document.getElementById("tempValue").textContent = e.target.value;
});

document
  .getElementById("saveLlmSettings")
  .addEventListener("click", async () => {
    const config = {
      provider: document.getElementById("llmProvider").value,
      base_url: document.getElementById("llmBaseUrl").value,
      model: document.getElementById("llmModel").value.trim(),
      fast_model: document.getElementById("llmFastModel")?.value.trim() || "",
      vision_model: document.getElementById("llmVisionModel")?.value.trim() || "",
      temperature: parseFloat(document.getElementById("llmTemp").value),
      max_tokens: parseInt(document.getElementById("llmMaxTokens").value),
    };
    const cursorSpeed = document.getElementById("skydiveCursorSpeed")?.value || "fast";

    try {
      const [res, dres] = await Promise.all([
        fetch(`${API_BASE}/api/settings/llm`, {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(config),
        }),
        fetch(`${API_BASE}/api/desktop/settings`, {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ cursor_speed: cursorSpeed }),
        }),
      ]);
      if (res.ok && dres.ok) {
        showToast("Settings saved!");
        checkLlmHealth();
      } else if (res.status === 401 || dres.status === 401) {
        showToast("Backend API token mismatch (401 Unauthorized)", "error");
      } else {
        showToast("Failed to save some settings", "error");
      }
    } catch (err) {
      showToast("Failed to save settings", "error");
    }
  });

document.getElementById("skydiveCursorSpeed")?.addEventListener("change", async (e) => {
  try {
    const res = await fetch(`${API_BASE}/api/desktop/settings`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ cursor_speed: e.target.value }),
    });
    if (res.ok) showToast(`Cursor speed set to ${e.target.value}`);
  } catch {}
});

document
  .getElementById("testLlmConnection")
  .addEventListener("click", checkLlmHealth);

async function checkLlmHealth() {
  const statusEl = document.getElementById("llmStatus");
  const connEl = document.getElementById("connectionStatus");
  const trayLlm = document.getElementById("vtLlmStatus");
  const modelEl = document.getElementById("llmModel");
  const modelsList = document.getElementById("modelsList");
  const clearModelsList = (msg) => {
    if (modelsList) modelsList.innerHTML = `<p class="muted">${escapeHtml(msg)}</p>`;
  };

  try {
    const res = await fetch(`${API_BASE}/api/settings/llm/health`);
    const data = await res.json().catch(() => ({}));

    if (res.status === 401) {
      const msg = "Auth Error (401) — API token mismatch";
      statusEl.innerHTML = `<div class="status-dot disconnected"></div><span>${escapeHtml(msg)}</span>`;
      connEl.innerHTML = `<div class="status-dot disconnected"></div><span>Backend Auth Error</span>`;
      if (trayLlm) trayLlm.textContent = "Auth Error";
      if (trayLlm) trayLlm.style.color = "var(--danger)";
      document.querySelector(".vt-llm-dot")?.classList.remove("online");
      document.querySelector(".vt-llm-dot")?.classList.add("offline");
      clearModelsList("Authentication required to list models.");
      return;
    }

    if (!res.ok) {
      const errMsg = data.detail || data.error || `HTTP ${res.status}`;
      statusEl.innerHTML = `<div class="status-dot disconnected"></div><span>${escapeHtml(errMsg)}</span>`;
      connEl.innerHTML = `<div class="status-dot disconnected"></div><span>Backend Error</span>`;
      if (trayLlm) trayLlm.textContent = "Error";
      if (trayLlm) trayLlm.style.color = "var(--danger)";
      clearModelsList("Unable to list models while backend returns an error.");
      return;
    }

    if (data.status === "connected") {
      const hasWarning = Boolean(data.warning);
      const label = hasWarning
        ? data.auto_detect
          ? "Connected (no model loaded)"
          : `Connected · ${data.warning}`
        : data.auto_detect && data.model
          ? `Connected · ${data.model}`
          : "Connected";
      const dotClass = hasWarning ? "warning" : "connected";
      statusEl.innerHTML = `<div class="status-dot ${dotClass}"></div><span>${escapeHtml(label)}</span>`;
      connEl.innerHTML = `<div class="status-dot ${dotClass}"></div><span>${escapeHtml(hasWarning ? (data.auto_detect ? "No Model Loaded" : "Model Not Loaded") : "LLM Connected")}</span>`;
      if (trayLlm) trayLlm.textContent = hasWarning ? "No Model" : "Online";
      if (trayLlm) trayLlm.style.color = hasWarning ? "var(--warning, #f59e0b)" : "var(--success)";
      document.querySelector(".vt-llm-dot")?.classList.toggle("online", !hasWarning);
      document.querySelector(".vt-llm-dot")?.classList.toggle("offline", hasWarning);
      if (modelEl && data.auto_detect) {
        modelEl.placeholder = data.model
          ? `Auto (${data.model})`
          : data.provider === "lmstudio"
            ? "Auto-detect loaded model from LM Studio"
            : "Auto-detect active model";
      }

      // Show available models (+ Auto chip)
      if (modelsList) {
        const loadedSet = new Set(data.loaded_models || []);
        const autoChip = `<span class="model-chip ${data.auto_detect ? "selected" : ""}" data-model="">Auto (loaded model)</span>`;
        const chips = (data.available_models || []).map((m) => {
          const isSelected = !data.auto_detect && m === data.model;
          const badge = loadedSet.has(m) ? " ●" : "";
          return `<span class="model-chip ${isSelected ? "selected" : ""}" data-model="${escapeAttr(m)}" title="${loadedSet.has(m) ? "Currently loaded" : "Not loaded"}">${escapeHtml(m + badge)}</span>`;
        });
        modelsList.innerHTML = autoChip + chips.join("");
        modelsList.querySelectorAll(".model-chip").forEach((chip) => {
          chip.addEventListener("click", () => selectModel(chip.dataset.model, chip));
        });
      }
    } else {
      statusEl.innerHTML = `<div class="status-dot disconnected"></div><span>${escapeHtml(data.error || "Disconnected")}</span>`;
      connEl.innerHTML = `<div class="status-dot disconnected"></div><span>LLM Disconnected</span>`;
      if (trayLlm) trayLlm.textContent = "Disconnected";
      if (trayLlm) trayLlm.style.color = "var(--danger)";
      document.querySelector(".vt-llm-dot")?.classList.remove("online");
      document.querySelector(".vt-llm-dot")?.classList.add("offline");
      clearModelsList("Connect to your LLM server to see available models.");
    }
  } catch (err) {
    statusEl.innerHTML = `<div class="status-dot disconnected"></div><span>Backend offline</span>`;
    connEl.innerHTML = `<div class="status-dot disconnected"></div><span>Backend Offline</span>`;
    if (trayLlm) trayLlm.textContent = "Offline";
    if (trayLlm) trayLlm.style.color = "var(--danger)";
    document.querySelector(".vt-llm-dot")?.classList.remove("online");
    document.querySelector(".vt-llm-dot")?.classList.add("offline");
    clearModelsList("Backend offline — cannot list models.");
  }
}

async function selectModel(model, chipEl) {
  document.getElementById("llmModel").value = model;
  document
    .querySelectorAll(".model-chip")
    .forEach((c) => c.classList.remove("selected"));
  if (chipEl) chipEl.classList.add("selected");
}

async function loadMemories() {
  try {
    const res = await fetch(`${API_BASE}/api/memory`);
    const data = await res.json();
    const list = document.getElementById("memoryList");

    if (Object.keys(data).length === 0) {
      list.innerHTML = `<p class="muted">No memories stored yet.</p>`;
      return;
    }

    list.innerHTML = Object.entries(data)
      .map(
        ([key, val]) => `
            <div class="path-item">
                <span><strong>${escapeHtml(key)}</strong>: ${escapeHtml(JSON.stringify(val))}</span>
                <button class="path-remove" data-memory-key="${escapeAttr(key)}" title="Delete">✕</button>
            </div>
        `,
      )
      .join("");
    list.querySelectorAll("button[data-memory-key]").forEach((btn) => {
      btn.addEventListener("click", () => deleteMemory(btn.dataset.memoryKey));
    });
  } catch (err) {
    // Backend not available
  }
}

async function deleteMemory(key) {
  try {
    await fetch(`${API_BASE}/api/memory/${key}`, { method: "DELETE" });
    loadMemories();
  } catch (err) {}
}

// ─── Permissions ────────────────────────────────
async function loadPermissions() {
  try {
    const res = await fetch(`${API_BASE}/api/permissions`);
    if (!res.ok) return;
    const config = await res.json();

    renderPathList("allowedPaths", config.allowed_paths || []);
    renderPathList("deniedPaths", config.denied_paths || []);
  } catch (err) {}
}

function renderPathList(containerId, paths) {
  const container = document.getElementById(containerId);
  if (paths.length === 0) {
    container.innerHTML = `<p class="muted" style="padding:4px 0">No paths configured</p>`;
    return;
  }
  container.innerHTML = paths
    .map(
      (p) => `
        <div class="path-item">
            <span>${escapeHtml(p)}</span>
            <button class="path-remove" data-remove-path="${escapeAttr(p)}" title="Remove">✕</button>
        </div>
    `,
    )
    .join("");
  container.querySelectorAll("button[data-remove-path]").forEach((btn) => {
    btn.addEventListener("click", () => removePath(containerId, btn.dataset.removePath));
  });
}

function removePath(containerId, path) {
  const container = document.getElementById(containerId);
  const items = container.querySelectorAll(".path-item");
  items.forEach((item) => {
    if (item.querySelector("span").textContent === path) item.remove();
  });
  if (container.children.length === 0) {
    container.innerHTML = `<p class="muted" style="padding:4px 0">No paths configured</p>`;
  }
}

document.getElementById("addAllowedPath").addEventListener("click", () => {
  const input = document.getElementById("newAllowedPath");
  if (!input.value.trim()) return;
  const container = document.getElementById("allowedPaths");
  const muted = container.querySelector(".muted");
  if (muted) muted.remove();
  const div = document.createElement("div");
  div.className = "path-item";
  div.innerHTML = `<span>${escapeHtml(input.value.trim())}</span><button class="path-remove" onclick="this.parentElement.remove()" title="Remove">✕</button>`;
  container.appendChild(div);
  input.value = "";
});

document.getElementById("addDeniedPath").addEventListener("click", () => {
  const input = document.getElementById("newDeniedPath");
  if (!input.value.trim()) return;
  const container = document.getElementById("deniedPaths");
  const muted = container.querySelector(".muted");
  if (muted) muted.remove();
  const div = document.createElement("div");
  div.className = "path-item";
  div.innerHTML = `<span>${escapeHtml(input.value.trim())}</span><button class="path-remove" onclick="this.parentElement.remove()" title="Remove">✕</button>`;
  container.appendChild(div);
  input.value = "";
});

document
  .getElementById("savePermissions")
  .addEventListener("click", async () => {
    const allowed = [
      ...document
        .getElementById("allowedPaths")
        .querySelectorAll(".path-item span"),
    ].map((s) => s.textContent);
    const denied = [
      ...document
        .getElementById("deniedPaths")
        .querySelectorAll(".path-item span"),
    ].map((s) => s.textContent);

    try {
      const res = await fetch(`${API_BASE}/api/permissions`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ allowed_paths: allowed, denied_paths: denied }),
      });
      if (res.ok) showToast("Permissions saved!");
    } catch (err) {
      showToast("Failed to save permissions", "error");
    }
  });

// ─── Provider Presets ───────────────────────────
document.getElementById("llmProvider").addEventListener("change", (e) => {
  const urlInput = document.getElementById("llmBaseUrl");
  switch (e.target.value) {
    case "lmstudio":
      urlInput.value = "http://127.0.0.1:1234/v1";
      break;
    case "ollama":
      urlInput.value = "http://127.0.0.1:11434/v1";
      break;
    case "openai_compatible":
      urlInput.value = "http://127.0.0.1:8080/v1";
      break;
  }
});

document.addEventListener("click", (e) => {
  const stepRow = e.target.closest("[data-open-file]");
  if (stepRow) {
    const p = stepRow.getAttribute("data-open-file");
    if (p) openFile(p);
    return;
  }
  const expAction = e.target.closest("[data-exp-action]");
  if (expAction) {
    const act = expAction.getAttribute("data-exp-action");
    const p = expAction.getAttribute("data-exp-path") || "";
    if (act === "navigate") Explorer.navigateTo(p);
    else if (act === "open") Explorer.openFile(p);
    else if (act === "preview") Explorer.previewFile(p);
    else if (act === "chat") Explorer.sendToChat(expAction.getAttribute("data-exp-msg") || p);
  }
});

// ─── System Telemetry ────────────────────────────
async function loadSystemStatus() {
  if (document.hidden) return;
  try {
    const res = await fetch(`${API_BASE}/api/stats/summary`).catch(() => null);
    if (!res?.ok) return;
    const data = await res.json();
    const toolEl = document.getElementById("sidebarToolCount");
    if (toolEl) toolEl.textContent = data.tools_count ?? 0;
    const memEl = document.getElementById("sidebarMemoryCount");
    if (memEl) memEl.textContent = data.memory_count ?? 0;
    const taskEl = document.getElementById("sidebarTaskCount");
    if (taskEl) taskEl.textContent = data.tasks_total ?? 0;

    const missionEl = document.getElementById("sidebarMissionText");
    if (missionEl) {
      const st = data.latest_task_status;
      missionEl.textContent =
        st === "executing"
          ? "EXECUTING TASK"
          : st === "awaiting_approval"
            ? "AWAITING AUTHORIZATION"
            : "STANDING BY";
    }
  } catch (err) {
    console.warn("System telemetry unavailable:", err);
  }
}

// ─── Init ───────────────────────────────────────
checkLlmHealth();
setInterval(checkLlmHealth, 30000);
loadSystemStatus();
setInterval(loadSystemStatus, 30000);

