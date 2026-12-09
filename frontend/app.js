/**
 * FileAgent — Frontend Application
 * Connects to FastAPI backend via REST + WebSocket
 */

const API_BASE =
  window.location.protocol.startsWith("http") && window.location.port === "8000"
    ? window.location.origin
    : "http://127.0.0.1:8000";
let ws = null;
let currentTaskId = null;
let currentPlan = null;
let permissionMode = "ask_each";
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
  { label: "Command Workspace", hint: "View", action: () => switchPage("chat") },
  { label: "File Explorer", hint: "View", action: () => switchPage("explorer") },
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

function switchPage(page) {
  const nav = document.getElementById(`nav-${page}`);
  if (nav) nav.click();
}

function openCommandPalette() {
  const modal = document.getElementById("cmdPaletteModal");
  const input = document.getElementById("cmdPaletteInput");
  if (!modal || !input) return;
  modal.style.display = "flex";
  input.value = "";
  cmdSelectedIndex = 0;
  renderCommandPalette("");
  setTimeout(() => input.focus(), 20);
}

function closeCommandPalette() {
  const modal = document.getElementById("cmdPaletteModal");
  if (modal) modal.style.display = "none";
}

function getFilteredCmdItems(query) {
  const q = (query || "").trim().toLowerCase();
  const matches = q
    ? CMD_ITEMS.filter((it) => it.label.toLowerCase().includes(q) || it.hint.toLowerCase().includes(q))
    : CMD_ITEMS;
  if (q) {
    matches.push({
      label: `Ask AEGIS: "${query.trim()}"`,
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

  [aiCore, strip].forEach((el) => {
    if (!el) return;
    el.classList.remove("thinking", "listening", "speaking", "executing");
    if (state !== "idle") el.classList.add(state);
  });

  const label = STATUS_LABELS[state] || STATUS_LABELS.idle;
  if (stripText) stripText.textContent = label;
  if (heroStatus) {
    const span = heroStatus.querySelector("span:last-child");
    if (span) span.textContent = `${label} — AEGIS ONLINE`;
  }
}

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
permissionDropdown.addEventListener("change", (e) => {
  permissionMode = e.target.value;
  console.log("Permission mode:", permissionMode);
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
        return `<tr class="step-file-row" data-open-file="${safePath}" style="cursor: pointer;" title="Click to open ${name}"><td>${icon} ${name}</td><td>${size}</td><td>${modified}</td></tr>`;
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

function getFileIcon(name) {
  const ext = (name || "").split(".").pop().toLowerCase();
  const icons = {
    pdf: "📄",
    doc: "📝",
    docx: "📝",
    txt: "📝",
    md: "📝",
    jpg: "🖼️",
    jpeg: "🖼️",
    png: "🖼️",
    gif: "🖼️",
    svg: "🖼️",
    webp: "🖼️",
    mp4: "🎬",
    mkv: "🎬",
    avi: "🎬",
    mov: "🎬",
    mp3: "🎵",
    wav: "🎵",
    flac: "🎵",
    ogg: "🎵",
    zip: "📦",
    tar: "📦",
    gz: "📦",
    rar: "📦",
    "7z": "📦",
    js: "⚡",
    ts: "⚡",
    py: "🐍",
    go: "🔵",
    rs: "🦀",
    c: "⚙️",
    cpp: "⚙️",
    java: "☕",
    html: "🌐",
    css: "🎨",
    json: "📋",
    yaml: "📋",
    yml: "📋",
    exe: "⚙️",
    sh: "⚙️",
    bin: "⚙️",
  };
  return icons[ext] || "📄";
}

function formatSize(bytes) {
  if (bytes == null || bytes === 0) return "0 B";
  const units = ["B", "KB", "MB", "GB", "TB"];
  const i = Math.floor(Math.log(bytes) / Math.log(1024));
  return (bytes / Math.pow(1024, i)).toFixed(i > 0 ? 1 : 0) + " " + units[i];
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
            <div class="history-item" onclick="viewTask('${task.id}')">
                <div class="history-info">
                    <div class="history-input">${escapeHtml(task.user_input)}</div>
                    <div class="history-meta">${task.goal || ""} · ${new Date(task.created_at).toLocaleString()}</div>
                </div>
                <span class="history-status ${task.status}">${task.status.replace(/_/g, " ")}</span>
            </div>
        `,
      )
      .join("");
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
    if (!res.ok) return;
    const config = await res.json();

    document.getElementById("llmProvider").value =
      config.provider || "lmstudio";
    document.getElementById("llmBaseUrl").value = config.base_url || "";
    document.getElementById("llmModel").value = config.model || "";
    document.getElementById("llmTemp").value = config.temperature || 0.3;
    document.getElementById("tempValue").textContent =
      config.temperature || 0.3;
    document.getElementById("llmMaxTokens").value = config.max_tokens || 4096;
  } catch (err) {
    // Backend not available
  }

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
    if (!res.ok) return;
    const data = await res.json();
    const tools = data.tools || [];
    if (!tools.length) {
      container.innerHTML = `<p class="muted">No tools registered.</p>`;
      return;
    }
    container.innerHTML = tools.map((t) => `
      <label class="tool-toggle-row" title="${escapeHtml(t.description || "")}">
        <span><strong>${escapeHtml(t.name)}</strong></span>
        <input type="checkbox" ${t.enabled !== false ? "checked" : ""} onchange="toggleToolEnabled('${escapeHtml(t.name)}', this.checked)">
      </label>
    `).join("");
  } catch {}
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
      model: document.getElementById("llmModel").value,
      temperature: parseFloat(document.getElementById("llmTemp").value),
      max_tokens: parseInt(document.getElementById("llmMaxTokens").value),
    };

    try {
      const res = await fetch(`${API_BASE}/api/settings/llm`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(config),
      });
      if (res.ok) {
        showToast("Settings saved!");
        checkLlmHealth();
      }
    } catch (err) {
      showToast("Failed to save settings", "error");
    }
  });

document
  .getElementById("testLlmConnection")
  .addEventListener("click", checkLlmHealth);

async function checkLlmHealth() {
  const statusEl = document.getElementById("llmStatus");
  const connEl = document.getElementById("connectionStatus");
  const trayLlm = document.getElementById("vtLlmStatus");

  try {
    const res = await fetch(`${API_BASE}/api/settings/llm/health`);
    const data = await res.json();

    if (data.status === "connected") {
      statusEl.innerHTML = `<div class="status-dot connected"></div><span>Connected</span>`;
      connEl.innerHTML = `<div class="status-dot connected"></div><span>LLM Connected</span>`;
      if (trayLlm) trayLlm.textContent = "Connected";
      if (trayLlm) trayLlm.style.color = "var(--success)";

      // Show available models
      const modelsList = document.getElementById("modelsList");
      if (data.available_models?.length > 0) {
        modelsList.innerHTML = data.available_models
          .map(
            (m) =>
              `<span class="model-chip ${m === data.model ? "selected" : ""}" onclick="selectModel('${m}')">${m}</span>`,
          )
          .join("");
      }
    } else {
      statusEl.innerHTML = `<div class="status-dot disconnected"></div><span>${data.error || "Disconnected"}</span>`;
      connEl.innerHTML = `<div class="status-dot disconnected"></div><span>LLM Disconnected</span>`;
      if (trayLlm) trayLlm.textContent = "Disconnected";
      if (trayLlm) trayLlm.style.color = "var(--danger)";
    }
  } catch (err) {
    statusEl.innerHTML = `<div class="status-dot disconnected"></div><span>Backend offline</span>`;
    connEl.innerHTML = `<div class="status-dot disconnected"></div><span>Backend Offline</span>`;
    if (trayLlm) trayLlm.textContent = "Offline";
    if (trayLlm) trayLlm.style.color = "var(--danger)";
  }
}

async function selectModel(model) {
  document.getElementById("llmModel").value = model;
  document
    .querySelectorAll(".model-chip")
    .forEach((c) => c.classList.remove("selected"));
  event.target.classList.add("selected");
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
                <button class="path-remove" onclick="deleteMemory('${escapeHtml(key)}')" title="Delete">✕</button>
            </div>
        `,
      )
      .join("");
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
            <button class="path-remove" onclick="removePath('${containerId}', '${escapeHtml(p)}')" title="Remove">✕</button>
        </div>
    `,
    )
    .join("");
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
      urlInput.value = "http://localhost:1234/v1";
      break;
    case "ollama":
      urlInput.value = "http://localhost:11434/v1";
      break;
    case "openai_compatible":
      urlInput.value = "http://localhost:8080/v1";
      break;
  }
});

// ─── Toast Notifications ────────────────────────
function showToast(msg, type = "success") {
  const toast = document.createElement("div");
  toast.className = `holo-toast${type === "error" ? " error" : ""}`;
  toast.textContent = msg;
  document.body.appendChild(toast);
  setTimeout(() => {
    toast.classList.add("fade-out");
    setTimeout(() => toast.remove(), 300);
  }, 2800);
}

// ─── Utility ────────────────────────────────────
function escapeHtml(str) {
  if (!str) return "";
  const div = document.createElement("div");
  div.textContent = str;
  return div.innerHTML;
}

function escapeAttr(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;");
}

function safeBase64(b64) {
  const s = String(b64 ?? "").replace(/\s+/g, "");
  return /^[A-Za-z0-9+/=]+$/.test(s) ? s : "";
}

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


// ══════════════════════════════════════════════════
// INTERACTIVE TERMINAL MODULE
// ══════════════════════════════════════════════════

const TerminalModule = (() => {
  let term = null;
  let fitAddon = null;
  let ws = null;
  let initialized = false;
  let reconnectDelay = 1000;
  let reconnectTimer = null;
  let listenersAttached = false;

  function init() {
    if (initialized && ws && ws.readyState === WebSocket.OPEN) {
      if (fitAddon) setTimeout(() => fitAddon.fit(), 100);
      return;
    }
    if (initialized && (!ws || ws.readyState === WebSocket.CLOSED)) {
      connectWebSocket();
      return;
    }

    const container = document.getElementById("xtermContainer");
    if (!container) return;

    if (typeof Terminal === "undefined") {
      container.innerHTML = `<div style="color:#ef4444;padding:20px">xterm.js not loaded. Check CDN connectivity.</div>`;
      return;
    }

    term = new Terminal({
      theme: {
        background: "#050810",
        foreground: "#e2e8f0",
        cursor: "#4ff3ff",
        cursorAccent: "#050810",
        selection: "rgba(79,243,255,0.2)",
        black: "#1e293b",
        red: "#f87171",
        green: "#4ade80",
        yellow: "#facc15",
        blue: "#60a5fa",
        magenta: "#a78bfa",
        cyan: "#4ff3ff",
        white: "#e2e8f0",
        brightBlack: "#475569",
        brightRed: "#fca5a5",
        brightGreen: "#86efac",
        brightYellow: "#fde047",
        brightBlue: "#93c5fd",
        brightMagenta: "#c4b5fd",
        brightCyan: "#67e8f9",
        brightWhite: "#f8fafc",
      },
      fontFamily: '"JetBrains Mono", "Cascadia Code", monospace',
      fontSize: 14,
      lineHeight: 1.4,
      cursorBlink: true,
      cursorStyle: "bar",
      scrollback: 5000,
      allowTransparency: true,
    });

    if (typeof FitAddon !== "undefined") {
      fitAddon = new FitAddon.FitAddon();
      term.loadAddon(fitAddon);
    }

    term.open(container);
    if (fitAddon) fitAddon.fit();

    if (!listenersAttached) {
      listenersAttached = true;
      term.onData((data) => {
        if (ws && ws.readyState === WebSocket.OPEN) {
          ws.send(JSON.stringify({ type: "input", data }));
        } else if (!ws || ws.readyState === WebSocket.CLOSED) {
          connectWebSocket();
        }
      });
      term.onResize(({ cols, rows }) => {
        if (ws && ws.readyState === WebSocket.OPEN) {
          ws.send(JSON.stringify({ type: "resize", rows, cols }));
        }
      });
      window.addEventListener("resize", () => {
        if (fitAddon) fitAddon.fit();
      });
    }

    const statusEl = document.getElementById("terminalStatus");
    if (statusEl) statusEl.textContent = "CONNECTING…";

    connectWebSocket();
    initialized = true;
  }

  async function connectWebSocket() {
    clearTimeout(reconnectTimer);
    if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) {
      return;
    }
    const wsUrl = await window.aegisWsUrl("/ws/terminal");
    ws = new WebSocket(wsUrl);
    ws.binaryType = "arraybuffer";

    ws.onopen = () => {
      reconnectDelay = 1000;
      const statusEl = document.getElementById("terminalStatus");
      if (statusEl) statusEl.textContent = "SHELL ACTIVE";
      term.write("\r\n\x1b[1;36m╔══════════════════════════════════════╗\x1b[0m\r\n");
      term.write("\x1b[1;36m║   AEGIS Interactive Terminal          ║\x1b[0m\r\n");
      term.write("\x1b[1;36m╚══════════════════════════════════════╝\x1b[0m\r\n\r\n");
      sendResize();
    };

    ws.onmessage = (event) => {
      try {
        const msg = JSON.parse(event.data);
        if (msg.type === "output") {
          term.write(msg.data);
        } else if (msg.type === "exit") {
          term.write("\r\n\x1b[1;33m[Shell exited — press any key to start a new session]\x1b[0m\r\n");
          const statusEl = document.getElementById("terminalStatus");
          if (statusEl) statusEl.textContent = "SHELL EXITED";
        } else if (msg.type === "error") {
          term.write(`\r\n\x1b[1;31m[Error: ${msg.message}]\x1b[0m\r\n`);
        }
      } catch (e) {}
    };

    ws.onclose = () => {
      const statusEl = document.getElementById("terminalStatus");
      if (statusEl) statusEl.textContent = "RECONNECTING…";
      const delay = reconnectDelay;
      reconnectDelay = Math.min(reconnectDelay * 2, 16000);
      term?.write(`\r\n\x1b[1;33m[Disconnected — reconnecting in ${Math.round(delay / 1000)}s…]\x1b[0m\r\n`);
      reconnectTimer = setTimeout(connectWebSocket, delay);
    };

    ws.onerror = () => {
      term?.write("\r\n\x1b[1;31m[WebSocket error — is the backend running?]\x1b[0m\r\n");
    };
  }

  function sendResize() {
    if (!term || !ws || ws.readyState !== WebSocket.OPEN) return;
    const dims = fitAddon ? { cols: term.cols, rows: term.rows } : { cols: 80, rows: 24 };
    ws.send(JSON.stringify({ type: "resize", ...dims }));
  }

  return { init };
})();


// ══════════════════════════════════════════════════
// FILE EXPLORER MODULE
// ══════════════════════════════════════════════════

const Explorer = (() => {
  // ─── State ──────────────────────────────────
  let currentPath = null;
  let historyStack = [];
  let historyIndex = -1;
  let viewMode = "grid"; // 'grid' | 'list'
  let selectedEntry = null;
  let currentEntries = [];
  let selectedPaths = new Set();
  let isSearchMode = false;
  let bookmarks = [];

  // ─── DOM refs ───────────────────────────────
  const el = (id) => document.getElementById(id);

  // ─── Init ───────────────────────────────────
  async function init() {
    await loadCommonFolders();
    await loadBookmarks();
    await loadRecentFolders();
    await navigate("~");
  }

  // ─── Navigation ─────────────────────────────
  async function navigate(path, addToHistory = true) {
    const expanded = path === "~" ? await getHomePath() : path;

    if (addToHistory) {
      // Trim forward history
      historyStack = historyStack.slice(0, historyIndex + 1);
      historyStack.push(expanded);
      historyIndex = historyStack.length - 1;
    }

    currentPath = expanded;
    updateNavButtons();
    updateBreadcrumb(expanded);
    isSearchMode = false;

    // Remove search banner if present
    const banner = document.querySelector(".search-results-banner");
    if (banner) banner.remove();

    await browseDirectory(expanded);
    await recordRecent(expanded);
    await loadRecentFolders();
    highlightActiveSidebarItem(expanded);
  }

  async function getHomePath() {
    try {
      const data = await apiFetch("/api/browse/common-folders");
      return data["Home"]?.path || "~";
    } catch {
      return "~";
    }
  }

  function goBack() {
    if (historyIndex > 0) {
      historyIndex--;
      navigate(historyStack[historyIndex], false);
    }
  }

  function goForward() {
    if (historyIndex < historyStack.length - 1) {
      historyIndex++;
      navigate(historyStack[historyIndex], false);
    }
  }

  function goUp() {
    if (!currentPath || currentPath === "/") return;
    const parts = currentPath.split("/").filter(Boolean);
    const parent = parts.length <= 1 ? "/" : "/" + parts.slice(0, -1).join("/");
    navigate(parent);
  }

  function updateNavButtons() {
    el("explorerBack").disabled = historyIndex <= 0;
    el("explorerForward").disabled = historyIndex >= historyStack.length - 1;
  }

  // ─── Breadcrumb ─────────────────────────────
  function updateBreadcrumb(path) {
    const crumb = el("explorerBreadcrumb");
    const parts = path.split("/").filter(Boolean);
    let html = `<span class="breadcrumb-item" data-path="/">/ root</span>`;
    let built = "";
    parts.forEach((part, i) => {
      built += "/" + part;
      const p = built;
      const isCurrent = i === parts.length - 1;
      html += `<span class="breadcrumb-sep">/</span>`;
      html += `<span class="breadcrumb-item ${isCurrent ? "current" : ""}" data-path="${escapeHtml(p)}">${escapeHtml(part)}</span>`;
    });
    crumb.innerHTML = html;
    crumb.querySelectorAll(".breadcrumb-item:not(.current)").forEach((item) => {
      item.addEventListener("click", () => navigate(item.dataset.path));
    });
    // Scroll to end
    crumb.scrollLeft = crumb.scrollWidth;
  }

  // ─── Browse ─────────────────────────────────
  async function browseDirectory(path) {
    showLoading();
    try {
      const showHidden = el("explorerShowHidden").checked;
      const sortBy = el("explorerSort").value;
      const params = new URLSearchParams({
        path,
        show_hidden: showHidden,
        sort_by: sortBy,
      });
      const data = await apiFetch(`/api/browse?${params}`);
      renderEntries(data.entries, data);
    } catch (err) {
      showError(`Cannot browse: ${err.message}`);
    }
  }

  function renderEntries(entries, meta = {}) {
    const container = el("explorerFiles");
    const status = el("explorerStatusText");
    currentEntries = entries || [];
    selectedPaths.clear();
    updateBulkBar();

    if (meta.path) {
      status.textContent = `${meta.dirs || 0} folders, ${meta.files || 0} files · ${meta.path}`;
    }

    if (!entries || entries.length === 0) {
      container.innerHTML = `<div class="explorer-empty">
                <svg width="40" height="40" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5"><path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"/></svg>
                <p>This folder is empty</p>
            </div>`;
      return;
    }

    if (viewMode === "grid") renderGrid(entries, container);
    else renderList(entries, container);
  }

  function updateBulkBar() {
    const bar = el("explorerBulkBar");
    const countEl = el("explorerBulkCount");
    if (!bar) return;
    if (selectedPaths.size > 0) {
      bar.style.display = "flex";
      if (countEl) countEl.textContent = `${selectedPaths.size} selected`;
    } else {
      bar.style.display = "none";
    }
  }

  function togglePathSelection(path, checked, itemEl) {
    if (checked) selectedPaths.add(path);
    else selectedPaths.delete(path);
    if (itemEl) itemEl.classList.toggle("bulk-selected", checked);
    updateBulkBar();
  }

  function toggleSelectAll() {
    if (!currentEntries.length) return;
    const allSelected = selectedPaths.size === currentEntries.length;
    selectedPaths.clear();
    document.querySelectorAll(".file-select-check").forEach((cb) => {
      cb.checked = !allSelected;
      const row = cb.closest(".file-card, .file-list-row");
      if (row) row.classList.toggle("bulk-selected", !allSelected);
      if (!allSelected && cb.dataset.path) selectedPaths.add(cb.dataset.path);
    });
    updateBulkBar();
  }

  function clearSelection() {
    selectedPaths.clear();
    document.querySelectorAll(".file-select-check").forEach((cb) => {
      cb.checked = false;
      cb.closest(".file-card, .file-list-row")?.classList.remove("bulk-selected");
    });
    updateBulkBar();
  }

  async function bulkCompress() {
    if (!selectedPaths.size) return;
    const paths = Array.from(selectedPaths);
    const defaultOut = `${currentPath || "~"}/archive_${Date.now()}.zip`;
    const output = prompt("Output archive path:", defaultOut);
    if (!output) return;
    try {
      await apiFetch("/api/fileop/compress", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ path: paths[0], sources: paths, output }),
      });
      showToast(`Compressed ${paths.length} item(s)`);
      clearSelection();
      browseDirectory(currentPath);
    } catch (e) {
      showToast(e.message || "Compress failed", "error");
    }
  }

  async function bulkMove() {
    if (!selectedPaths.size) return;
    const paths = Array.from(selectedPaths);
    const target = prompt("Move selected items to directory:", currentPath || "~");
    if (!target) return;
    try {
      const data = await apiFetch("/api/fileop/batch-move-paths", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ paths, target }),
      });
      showToast(data.message || `Moved ${paths.length} item(s)`);
      clearSelection();
      browseDirectory(currentPath);
    } catch (e) {
      showToast(e.message || "Move failed", "error");
    }
  }

  async function bulkTrash() {
    if (!selectedPaths.size) return;
    const paths = Array.from(selectedPaths);
    if (!confirm(`Move ${paths.length} selected item(s) to Trash?`)) return;
    try {
      const data = await apiFetch("/api/fileop/batch-trash", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ paths }),
      });
      showToast(data.message || `Trashed ${paths.length} item(s)`);
      clearSelection();
      browseDirectory(currentPath);
    } catch (e) {
      showToast(e.message || "Trash failed", "error");
    }
  }

  function renderGrid(entries, container) {
    const grid = document.createElement("div");
    grid.className = "files-grid";
    entries.forEach((entry) => {
      const card = document.createElement("div");
      card.className = `file-card ${entry.is_dir ? "dir-card" : ""}`;
      const icon = entry.is_dir ? "📁" : getFileIcon(entry.name);
      const size = entry.is_dir
        ? ""
        : `<div class="file-size">${entry.size_formatted || formatSize(entry.size)}</div>`;
      card.innerHTML = `<input type="checkbox" class="file-select-check" data-path="${escapeHtml(entry.path)}" title="Select"><div class="file-icon">${icon}</div><div class="file-name">${escapeHtml(entry.name)}</div>${size}`;
      const cb = card.querySelector(".file-select-check");
      cb.addEventListener("click", (e) => e.stopPropagation());
      cb.addEventListener("change", (e) => togglePathSelection(entry.path, e.target.checked, card));
      card.addEventListener("click", () => onEntryClick(entry, card));
      card.addEventListener("dblclick", () => onEntryDblClick(entry));
      grid.appendChild(card);
    });
    container.innerHTML = "";
    container.appendChild(grid);
  }

  function renderList(entries, container) {
    const wrap = document.createElement("div");
    wrap.className = "files-list";
    const header = document.createElement("div");
    header.className = "list-header";
    header.innerHTML = `<span></span><span>Name</span><span>Size</span><span>Modified</span><span>Permissions</span>`;
    wrap.appendChild(header);
    entries.forEach((entry) => {
      const row = document.createElement("div");
      row.className = "file-list-row";
      const icon = entry.is_dir ? "📁" : getFileIcon(entry.name);
      const size = entry.is_dir
        ? "—"
        : entry.size_formatted || formatSize(entry.size);
      const mod = entry.modified
        ? new Date(entry.modified).toLocaleDateString()
        : "—";
      const perms = entry.permissions || "";
      row.innerHTML = `
                <span class="row-icon"><input type="checkbox" class="file-select-check" data-path="${escapeHtml(entry.path)}" title="Select"> ${icon}</span>
                <span class="row-name">${escapeHtml(entry.name)}</span>
                <span class="row-size">${size}</span>
                <span class="row-modified">${mod}</span>
                <span class="row-perms">${escapeHtml(perms)}</span>`;
      const cb = row.querySelector(".file-select-check");
      cb.addEventListener("click", (e) => e.stopPropagation());
      cb.addEventListener("change", (e) => togglePathSelection(entry.path, e.target.checked, row));
      row.addEventListener("click", () => onEntryClick(entry, row));
      row.addEventListener("dblclick", () => onEntryDblClick(entry));
      wrap.appendChild(row);
    });
    container.innerHTML = "";
    container.appendChild(wrap);
  }

  function onEntryClick(entry, el_) {
    // Deselect all
    document
      .querySelectorAll(".file-card.selected, .file-list-row.selected")
      .forEach((e) => e.classList.remove("selected"));
    el_.classList.add("selected");
    selectedEntry = entry;
    if (isSearchMode) {
      // In search mode, single-click opens the file or navigates to directory
      onEntryDblClick(entry);
    } else {
      showInfoPanel(entry);
    }
  }

  function onEntryDblClick(entry) {
    if (entry.is_dir) {
      navigate(entry.path);
    } else {
      openFile(entry.path);
    }
  }

  // ─── Info Panel ─────────────────────────────
  function showInfoPanel(entry) {
    el("infoPanelEmpty").style.display = "none";
    el("infoPanelContent").style.display = "block";
    const icon = entry.is_dir ? "📁" : getFileIcon(entry.name);
    const rows = [
      ["Type", entry.is_dir ? "Directory" : entry.extension || "File"],
      [
        "Size",
        entry.is_dir ? "—" : entry.size_formatted || formatSize(entry.size),
      ],
      ["Owner", entry.owner || "—"],
      ["Perms", entry.permissions || "—"],
      [
        "Modified",
        entry.modified ? new Date(entry.modified).toLocaleString() : "—",
      ],
      [
        "Created",
        entry.created ? new Date(entry.created).toLocaleString() : "—",
      ],
      ["Path", entry.path],
    ];
    const tableRows = rows
      .map(
        ([k, v]) => `<tr><td>${k}</td><td>${escapeHtml(String(v))}</td></tr>`,
      )
      .join("");

    const safeAttrPath = escapeAttr(entry.path);
    const actions = entry.is_dir
      ? `<button class="info-action-btn" data-exp-action="navigate" data-exp-path="${safeAttrPath}">📂 Open</button>
               <button class="info-action-btn" data-exp-action="chat" data-exp-msg="${escapeAttr("Browse " + entry.path)}">💬 Chat</button>`
      : `<button class="info-action-btn" data-exp-action="open" data-exp-path="${safeAttrPath}">🚀 Open</button>
               <button class="info-action-btn" data-exp-action="preview" data-exp-path="${safeAttrPath}">👁️ Preview</button>
               <button class="info-action-btn" data-exp-action="chat" data-exp-msg="${escapeAttr("Show metadata for " + entry.path)}">ℹ️ Info</button>
               <button class="info-action-btn" data-exp-action="chat" data-exp-msg="${escapeAttr("Copy " + entry.path + " to ...")}">📋 Copy</button>
               <button class="info-action-btn danger" data-exp-action="chat" data-exp-msg="${escapeAttr("Delete " + entry.path)}">🗑️ Delete</button>`;

    el("infoPanelContent").innerHTML = `
            <div class="info-panel-icon">${icon}</div>
            <div class="info-panel-name">${escapeHtml(entry.name)}</div>
            <div class="info-panel-actions">${actions}</div>
            <table class="info-meta-table">${tableRows}</table>
            <div id="filePreviewArea"></div>`;
  }

  function hideInfoPanel() {
    el("infoPanelEmpty").style.display = "";
    el("infoPanelContent").style.display = "none";
    selectedEntry = null;
  }

  // ─── Quick access sidebar ────────────────────
  async function loadCommonFolders() {
    try {
      const data = await apiFetch("/api/browse/common-folders");
      const container = el("commonFolders");
      container.innerHTML = "";
      const folderSvg = `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"/></svg>`;
      Object.entries(data).forEach(([name, info]) => {
        if (!info.exists) return;
        const item = document.createElement("div");
        item.className = "sidebar-folder-item";
        item.innerHTML = `${folderSvg}<span class="folder-name">${escapeHtml(name)}</span>`;
        item.dataset.path = info.path;
        item.addEventListener("click", () => navigate(info.path));
        container.appendChild(item);
      });
    } catch {}
  }

  async function loadBookmarks() {
    try {
      bookmarks = await apiFetch("/api/bookmarks");
      renderBookmarks();
    } catch {}
  }

  function renderBookmarks() {
    const container = el("bookmarkList");
    el("bookmarkCount").textContent = bookmarks.length;
    if (bookmarks.length === 0) {
      container.innerHTML = `<div style="padding:6px 14px;font-size:0.75rem;color:var(--text-muted)">No bookmarks yet</div>`;
      return;
    }
    const folderSvg = `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="m19 21-7-4-7 4V5a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2v16z"/></svg>`;
    container.innerHTML = "";
    bookmarks.forEach((path) => {
      const name = path.split("/").pop() || path;
      const item = document.createElement("div");
      item.className = "sidebar-folder-item";
      item.innerHTML = `${folderSvg}<span class="folder-name" title="${escapeHtml(path)}">${escapeHtml(name)}</span>
                <button class="folder-remove" title="Remove bookmark">✕</button>`;
      item.addEventListener("click", (e) => {
        if (!e.target.classList.contains("folder-remove")) navigate(path);
      });
      item
        .querySelector(".folder-remove")
        .addEventListener("click", async (e) => {
          e.stopPropagation();
          await apiFetch(`/api/bookmarks?path=${encodeURIComponent(path)}`, {
            method: "DELETE",
          });
          await loadBookmarks();
        });
      container.appendChild(item);
    });
  }

  async function loadRecentFolders() {
    try {
      const recent = await apiFetch("/api/recent-folders");
      const container = el("recentFolders");
      if (recent.length === 0) {
        container.innerHTML = `<div style="padding:6px 14px;font-size:0.75rem;color:var(--text-muted)">No recent folders</div>`;
        return;
      }
      const folderSvg = `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/></svg>`;
      container.innerHTML = "";
      recent.slice(0, 8).forEach((path) => {
        const name = path.split("/").pop() || path;
        const item = document.createElement("div");
        item.className = "sidebar-folder-item";
        item.innerHTML = `${folderSvg}<span class="folder-name" title="${escapeHtml(path)}">${escapeHtml(name)}</span>`;
        item.addEventListener("click", () => navigate(path));
        container.appendChild(item);
      });
    } catch {}
  }

  async function recordRecent(path) {
    try {
      await apiFetch(`/api/recent-folders?path=${encodeURIComponent(path)}`, {
        method: "POST",
      });
    } catch {}
  }

  async function toggleBookmark() {
    if (!currentPath) return;
    const isBookmarked = bookmarks.includes(currentPath);
    if (isBookmarked) {
      await apiFetch(`/api/bookmarks?path=${encodeURIComponent(currentPath)}`, {
        method: "DELETE",
      });
    } else {
      await apiFetch(`/api/bookmarks?path=${encodeURIComponent(currentPath)}`, {
        method: "POST",
      });
    }
    await loadBookmarks();
    updateBookmarkBtn();
  }

  function updateBookmarkBtn() {
    const btn = el("explorerBookmark");
    const isBookmarked = bookmarks.includes(currentPath);
    btn.classList.toggle("active-btn", isBookmarked);
    btn.title = isBookmarked ? "Remove bookmark" : "Bookmark this folder";
  }

  function highlightActiveSidebarItem(path) {
    document.querySelectorAll(".sidebar-folder-item").forEach((item) => {
      item.classList.toggle("active-folder", item.dataset.path === path);
    });
    updateBookmarkBtn();
  }

  // ─── Search ─────────────────────────────────
  async function runSearch() {
    const query = el("explorerSearchInput").value.trim();
    const searchMode = el("filterSearchMode").value;

    if (!query && searchMode !== "filename") {
      showError("Please enter a search query");
      return;
    }

    showLoading();
    isSearchMode = true;

    try {
      let data;
      const basePath = currentPath || "~";

      switch (searchMode) {
        case "documents":
          data = await apiFetch("/api/search/documents", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              path: basePath,
              query,
              extensions: el("filterExt").value,
              case_sensitive: false,
              max_files: 50,
              max_results: 30,
              recursive: true,
            }),
          });
          data.results = data.results || [];
          break;

        case "semantic":
          data = await apiFetch("/api/search/semantic", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              path: basePath,
              query,
              extensions: el("filterExt").value,
              max_files: 50,
              max_results: 30,
              recursive: true,
            }),
          });
          data.results = data.results || [];
          break;

        case "code":
          data = await apiFetch("/api/search/code", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              path: basePath,
              query,
              language: el("filterLang").value,
              search_in: "all",
              max_results: 30,
              recursive: true,
              include_tests: true,
            }),
          });
          data.results = data.results || [];
          break;

        default: // filename
          data = await apiFetch("/api/search", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              path: basePath,
              query,
              fuzzy: el("filterFuzzy").checked,
              regex: el("filterRegex").checked,
              extensions: el("filterExt").value,
              min_size: el("filterMinSize").value,
              max_size: el("filterMaxSize").value,
              modified_after: el("filterAfter").value,
              modified_before: el("filterBefore").value,
              created_after: el("filterCreatedAfter").value,
              created_before: el("filterCreatedBefore").value,
              owner: el("filterOwner").value,
              include_hidden: el("filterHidden").checked,
              include_dirs: el("filterDirs").checked,
              recursive: true,
            }),
          });
          data.results = data.results || [];
          break;
      }

      // Show banner
      const existingBanner = document.querySelector(".search-results-banner");
      if (existingBanner) existingBanner.remove();
      const banner = document.createElement("div");
      banner.className = "search-results-banner";
      const resultCount = data.total != null ? data.total : data.results.length;
      banner.innerHTML = `🔍 Found <strong>${resultCount}</strong> result${resultCount !== 1 ? "s" : ""} for "${escapeHtml(query || "(filters)")}${data.truncated ? " (truncated)" : ""}"
                <button onclick="Explorer.clearSearch()">✕ Clear</button>`;
      el("explorerMain")?.insertBefore(banner, el("explorerFiles")) ||
        el("explorerFiles").parentNode.insertBefore(
          banner,
          el("explorerFiles"),
        );

      renderEntries(data.results, { path: currentPath });
      el("explorerStatusText").textContent =
        `${data.results.length} results · ${searchMode} search in ${currentPath}`;
    } catch (err) {
      showError(`Search failed: ${err.message}`);
    }
  }

  function clearSearch() {
    el("explorerSearchInput").value = "";
    el("explorerSearchClear").style.display = "none";
    isSearchMode = false;
    const banner = document.querySelector(".search-results-banner");
    if (banner) banner.remove();
    browseDirectory(currentPath);
  }

  // ─── View mode ──────────────────────────────
  function setViewMode(mode) {
    viewMode = mode;
    el("viewGrid").classList.toggle("active", mode === "grid");
    el("viewList").classList.toggle("active", mode === "list");
    if (!isSearchMode) browseDirectory(currentPath);
  }

  // ─── Helpers ────────────────────────────────
  function showLoading() {
    el("explorerFiles").innerHTML =
      `<div class="explorer-loading"><div class="loading-spinner"></div><span>Loading...</span></div>`;
  }

  function showError(msg) {
    el("explorerFiles").innerHTML =
      `<div class="explorer-empty"><p>⚠️ ${escapeHtml(msg)}</p></div>`;
    el("explorerStatusText").textContent = "Error";
  }

  async function apiFetch(url, opts = {}) {
    const res = await fetch(`${API_BASE}${url}`, opts);
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      throw new Error(err.detail || `HTTP ${res.status}`);
    }
    return res.json();
  }

  // ─── Public API ─────────────────────────────
  function navigateTo(path) {
    navigate(path);
  }

  function sendToChat(text) {
    document
      .querySelectorAll(".nav-item")
      .forEach((b) => b.classList.remove("active"));
    document
      .querySelectorAll(".page")
      .forEach((p) => p.classList.remove("active"));
    document.getElementById("nav-chat").classList.add("active");
    document.getElementById("page-chat").classList.add("active");
    chatInput.value = text;
    chatInput.focus();
  }

  // ─── Wire up events ─────────────────────────
  function wireEvents() {
    el("explorerBack").addEventListener("click", goBack);
    el("explorerForward").addEventListener("click", goForward);
    el("explorerUp").addEventListener("click", goUp);
    el("explorerRefresh").addEventListener("click", () =>
      browseDirectory(currentPath),
    );
    el("explorerBookmark").addEventListener("click", toggleBookmark);
    el("explorerShowHidden").addEventListener("change", () =>
      browseDirectory(currentPath),
    );
    el("explorerSort").addEventListener("change", () =>
      browseDirectory(currentPath),
    );

    el("viewGrid").addEventListener("click", () => setViewMode("grid"));
    el("viewList").addEventListener("click", () => setViewMode("list"));
    el("explorerSelectAll")?.addEventListener("click", toggleSelectAll);

    el("explorerSearchToggleFilters").addEventListener("click", () => {
      const f = el("explorerFilters");
      f.style.display = f.style.display === "none" ? "block" : "none";
    });

    el("explorerSearchInput").addEventListener("input", (e) => {
      el("explorerSearchClear").style.display = e.target.value
        ? "flex"
        : "none";
    });

    el("explorerSearchInput").addEventListener("keydown", (e) => {
      if (e.key === "Enter") runSearch();
      if (e.key === "Escape") clearSearch();
    });

    el("explorerSearchClear").addEventListener("click", clearSearch);
    el("runSearch").addEventListener("click", runSearch);
    el("clearFilters").addEventListener("click", () => {
      [
        "filterExt",
        "filterMinSize",
        "filterMaxSize",
        "filterAfter",
        "filterBefore",
        "filterCreatedAfter",
        "filterCreatedBefore",
        "filterOwner",
      ].forEach((id) => (el(id).value = ""));
      [
        "filterFuzzy",
        "filterRegex",
        "filterHidden",
        "filterDirs",
        "filterContent",
      ].forEach((id) => (el(id).checked = false));
      el("filterSearchMode").value = "filename";
      el("filterLang").value = "";
      updateFilterVisibility();
    });

    // Search mode toggle — show/hide relevant filters
    function updateFilterVisibility() {
      const mode = el("filterSearchMode").value;
      const isFilename = mode === "filename";
      const isCode = mode === "code";
      // Show filename/metadata filters only in filename mode
      [
        "filterFuzzyWrap",
        "filterRegexWrap",
        "filterHiddenWrap",
        "filterDirsWrap",
      ].forEach((id) => {
        el(id).style.display = isFilename ? "" : "none";
      });
      el("filterContentWrap").style.display = "none";
      // Show language filter only in code mode
      el("filterLangGroup").style.display = isCode ? "" : "none";
      // Show extension filter in filename and documents mode
      el("filterExt").closest(".filter-group").style.display =
        isFilename || mode === "documents" ? "" : "none";
      // Placeholder
      el("explorerSearchInput").placeholder = isCode
        ? "Search code (function, class, variable)..."
        : mode === "semantic"
          ? "Describe what you're looking for..."
          : mode === "documents"
            ? "Search inside documents..."
            : "Search files... (press / to focus)";
    }
    el("filterSearchMode").addEventListener("change", updateFilterVisibility);
    updateFilterVisibility();

    // Global Keyboard Shortcuts
    document.addEventListener("keydown", (e) => {
      // 1. Slash '/' key to focus explorer search when on explorer page
      if (
        e.key === "/" &&
        document.getElementById("page-explorer").classList.contains("active") &&
        document.activeElement.tagName !== "INPUT" &&
        document.activeElement.tagName !== "TEXTAREA"
      ) {
        e.preventDefault();
        el("explorerSearchInput").focus();
      }

      // 2. Ctrl+K or Cmd+K: Open global Command Palette
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        openCommandPalette();
      }

      // 2b. Ctrl+B or Cmd+B: Toggle sidebar rail
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "b") {
        e.preventDefault();
        document.getElementById("sidebar")?.classList.toggle("collapsed");
      }

      // 3. Escape key: Close Command Palette, modals, popups or previews
      if (e.key === "Escape") {
        closeCommandPalette();
        document.querySelectorAll(".modal.active, .popup.active, .overlay.active").forEach((m) => {
          m.classList.remove("active");
        });
      }
    });

    // Init when explorer page is opened
    document.getElementById("nav-explorer").addEventListener("click", () => {
      if (!currentPath) init();
    });
  }

  wireEvents();

  // ─── Open file with system app ──────────────
  async function openFile(path) {
    try {
      const res = await fetch(
        `${API_BASE}/api/open?path=${encodeURIComponent(path)}`,
        {
          method: "POST",
        },
      );
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        showToast(err.detail || "Failed to open file", "error");
      } else {
        showToast(`Opened: ${path.split("/").pop()}`);
      }
    } catch (err) {
      showToast("Cannot connect to backend", "error");
    }
  }

  // ─── Preview file content inline ────────────
  async function previewFile(path) {
    const area = document.getElementById("filePreviewArea");
    if (!area) return;

    area.innerHTML = `<div class="file-preview-loading"><div class="loading-spinner" style="width:20px;height:20px;border-width:2px"></div> Loading preview...</div>`;

    try {
      const res = await fetch(
        `${API_BASE}/api/preview?path=${encodeURIComponent(path)}`,
      );
      const data = await res.json();

      if (!data.success) {
        // Binary or too large — show appropriate message
        if (data.data?.binary) {
          area.innerHTML = `<div class="file-preview-msg">
                        <p>🔒 Binary file (${escapeHtml(data.data.extension || "")})</p>
                        <button class="info-action-btn" data-exp-action="open" data-exp-path="${escapeAttr(path)}">🚀 Open with system app</button>
                    </div>`;
        } else if (data.data?.too_large) {
          area.innerHTML = `<div class="file-preview-msg">
                        <p>📦 File too large for preview (${formatSize(data.data.size)})</p>
                        <button class="info-action-btn" data-exp-action="open" data-exp-path="${escapeAttr(path)}">🚀 Open with system app</button>
                    </div>`;
        } else {
          area.innerHTML = `<div class="file-preview-msg"><p>⚠️ ${escapeHtml(data.message)}</p></div>`;
        }
        return;
      }

      const d = data.data;
      if (d.kind === "image" && d.image_base64) {
        const cleanB64 = safeBase64(d.image_base64);
        area.innerHTML = `
                <div class="file-preview-header">
                    <span>🖼️ Image · ${escapeHtml(d.extension || "")} · ${formatSize(d.size)}</span>
                    <button class="explorer-btn" data-exp-action="open" data-exp-path="${escapeAttr(path)}">🚀 Open</button>
                </div>
                ${cleanB64 ? `<img class="file-preview-image" src="data:${escapeAttr(d.mime || "image/png")};base64,${cleanB64}" alt="Preview"/>` : `<p>Invalid image data</p>`}`;
        return;
      }

      if (d.kind === "media") {
        const dur = d.duration_seconds ? `${Math.floor(d.duration_seconds / 60)}:${String(Math.floor(d.duration_seconds % 60)).padStart(2, "0")}` : "?";
        area.innerHTML = `
                <div class="file-preview-header">
                    <span>🎵 Media · ${dur} · ${formatSize(d.size)}</span>
                    <button class="explorer-btn" data-exp-action="open" data-exp-path="${escapeAttr(path)}">🚀 Open</button>
                </div>
                <div class="results-metadata" style="margin-top:8px">
                    <div><strong>Format:</strong> ${escapeHtml(d.format || d.extension || "?")}</div>
                    ${d.bitrate_kbps ? `<div><strong>Bitrate:</strong> ${d.bitrate_kbps} kbps</div>` : ""}
                </div>`;
        return;
      }

      const ext = d.extension || "";
      const lang =
        {
          ".py": "python",
          ".js": "javascript",
          ".ts": "typescript",
          ".html": "html",
          ".css": "css",
          ".json": "json",
          ".yaml": "yaml",
          ".yml": "yaml",
          ".md": "markdown",
          ".sh": "bash",
          ".rs": "rust",
          ".go": "go",
          ".c": "c",
          ".cpp": "cpp",
          ".java": "java",
          ".rb": "ruby",
          ".xml": "xml",
          ".sql": "sql",
          ".toml": "toml",
        }[ext] || "";

      area.innerHTML = `
                <div class="file-preview-header">
                    <span>📄 Preview · ${d.lines} lines${d.truncated ? " (truncated)" : ""} · ${formatSize(d.size)}</span>
                    <button class="explorer-btn" data-exp-action="open" data-exp-path="${escapeAttr(path)}">🚀 Open</button>
                </div>
                <pre class="file-preview-code" data-lang="${lang}"><code>${escapeHtml(d.content)}</code></pre>`;
    } catch (err) {
      area.innerHTML = `<div class="file-preview-msg"><p>⚠️ ${escapeHtml(err.message)}</p></div>`;
    }
  }

  async function pickNativeFolder() {
    if (!window.aegisDesktop?.pickFolder) return;
    const chosen = await window.aegisDesktop.pickFolder("Open Folder in AEGIS Explorer");
    if (chosen) navigate(chosen);
  }

  return {
    init,
    navigateTo,
    sendToChat,
    clearSearch,
    openFile,
    previewFile,
    pickNativeFolder,
    bulkCompress,
    bulkMove,
    bulkTrash,
    clearSelection,
  };
})();

/* ══════════════════════════════════════════════════════
   PHASE 2 — JAVASCRIPT
   ══════════════════════════════════════════════════════ */

const API = API_BASE;

// ── Utilities ────────────────────────────────────────────────────────────────

function phase2Output(id, data) {
    const el = document.getElementById(id);
    if (!el) return;
    if (typeof data === 'object') {
        el.textContent = JSON.stringify(data, null, 2);
    } else {
        el.textContent = String(data);
    }
}

async function apiFetch(path, options = {}) {
    try {
        const res = await fetch(API + path, {
            headers: { 'Content-Type': 'application/json' },
            ...options,
        });
        const json = await res.json();
        return { ok: res.ok, data: json };
    } catch (e) {
        return { ok: false, data: { detail: String(e) } };
    }
}

// ── Plugin Tabs ──────────────────────────────────────────────────────────────

function pluginTab(name) {
    document.querySelectorAll('.phase2-tab').forEach(t => t.classList.remove('active'));
    document.querySelectorAll('.phase2-tab-panel').forEach(p => p.style.display = 'none');
    event.target.classList.add('active');
    const panel = document.getElementById('plugin-' + name);
    if (panel) panel.style.display = '';
}

// ── Desktop: Clipboard ───────────────────────────────────────────────────────

async function desktopClipRead() {
    const r = await apiFetch('/api/desktop/clipboard');
    if (r.ok) {
        phase2Output('clipOutput', r.data.content || '(empty)');
    } else {
        phase2Output('clipOutput', '❌ ' + (r.data.detail || 'Error'));
    }
}

async function desktopClipWrite() {
    const text = document.getElementById('clipWriteInput').value;
    if (!text) return;
    const r = await apiFetch('/api/desktop/clipboard', {
        method: 'POST',
        body: JSON.stringify({ text }),
    });
    if (r.ok) {
        phase2Output('clipOutput', `✅ Copied ${r.data.written} chars to clipboard`);
    } else {
        phase2Output('clipOutput', '❌ ' + (r.data.detail || 'Error'));
    }
}

async function desktopClipHistory() {
    const r = await apiFetch('/api/desktop/clipboard/history?limit=10');
    if (r.ok) {
        const items = r.data.history || [];
        if (!items.length) {
            phase2Output('clipOutput', 'No clipboard history yet.');
            return;
        }
        const lines = items.map((h, i) => `[${i + 1}] ${new Date(h.timestamp).toLocaleTimeString()}: ${h.content.slice(0, 60)}`);
        phase2Output('clipOutput', lines.join('\n'));
    } else {
        phase2Output('clipOutput', '❌ ' + (r.data.detail || 'Error'));
    }
}

// ── Desktop: Screenshot ──────────────────────────────────────────────────────

async function desktopScreenshot() {
    const mode = document.getElementById('screenshotMode').value;
    const delay = parseInt(document.getElementById('screenshotDelay').value) || 0;
    phase2Output('screenshotOutput', '📸 Capturing...');
    const r = await apiFetch('/api/desktop/screenshot', {
        method: 'POST',
        body: JSON.stringify({ mode, delay }),
    });
    if (r.ok) {
        phase2Output('screenshotOutput', `✅ Saved: ${r.data.path}`);
    } else {
        phase2Output('screenshotOutput', '❌ ' + (r.data.detail || 'Error'));
    }
}

// ── Desktop: Notifications ───────────────────────────────────────────────────

async function desktopNotify() {
    const title = document.getElementById('notifyTitle').value.trim();
    if (!title) { phase2Output('notifyOutput', '⚠️ Title is required'); return; }
    const body = document.getElementById('notifyBody').value.trim();
    const urgency = document.getElementById('notifyUrgency').value;

    const r = await apiFetch('/api/desktop/notify', {
        method: 'POST',
        body: JSON.stringify({ title, body, urgency }),
    });
    phase2Output('notifyOutput', r.ok ? '✅ ' + r.data.message : '❌ ' + (r.data.detail || 'Error'));
}

// ── Desktop: Windows ─────────────────────────────────────────────────────────

async function desktopListWindows() {
    const r = await apiFetch('/api/desktop/windows');
    if (r.ok) {
        const wins = r.data.windows || [];
        if (!wins.length) { phase2Output('windowsOutput', 'No windows found (install wmctrl).'); return; }
        const lines = wins.map(w =>
            `[${w.id}] PID:${w.pid || '?'} — ${w.title || '(no title)'}`
        );
        const output = `${wins.length} windows:\n` + lines.join('\n');
        phase2Output('windowsOutput', output);
    } else {
        phase2Output('windowsOutput', '❌ ' + (r.data.detail || 'Error'));
    }
}

async function desktopActiveWindow() {
    const r = await apiFetch('/api/desktop/windows/active');
    if (r.ok) {
        phase2Output('windowsOutput', JSON.stringify(r.data, null, 2));
    } else {
        phase2Output('windowsOutput', '❌ ' + (r.data.detail || 'Error'));
    }
}

// ── Desktop: Display Info ────────────────────────────────────────────────────

async function desktopDisplayInfo() {
    const r = await apiFetch('/api/desktop/displays');
    if (r.ok) {
        const monitors = r.data.monitors || [];
        const lines = monitors.map(m =>
            `${m.name}${m.primary ? ' (primary)' : ''}: ${m.connected ? 'connected' : 'disconnected'} ${m.resolution || ''}`
        );
        phase2Output('displayOutput', lines.join('\n') || 'No monitors detected');
    } else {
        phase2Output('displayOutput', '❌ ' + (r.data.detail || 'Error'));
    }
}

// ── Scheduler ────────────────────────────────────────────────────────────────

function schedulerTriggerChanged() {
    const type = document.getElementById('jobTriggerType').value;
    const iG = document.getElementById('jobIntervalGroup');
    const cG = document.getElementById('jobCronGroup');
    const dG = document.getElementById('jobDatetimeGroup');
    if (iG) iG.style.display = (type === 'interval') ? '' : 'none';
    if (cG) cG.style.display = (type === 'cron') ? '' : 'none';
    if (dG) dG.style.display = (type === 'datetime') ? '' : 'none';
}

async function schedulerCreateJob() {
    const name        = document.getElementById('jobName').value.trim();
    const triggerType = document.getElementById('jobTriggerType').value;
    const actionType  = document.getElementById('jobActionType').value;
    const command     = document.getElementById('jobActionCommand').value.trim();

    if (!name) { phase2Output('schedulerCreateOutput', '⚠️ Name is required'); return; }

    let triggerData = {};
    if (triggerType === 'interval') {
        triggerData = { interval: document.getElementById('jobInterval').value || '1h' };
    } else if (triggerType === 'cron') {
        triggerData = { cron: (document.getElementById('jobCron')?.value || '').trim() };
    } else if (triggerType === 'datetime') {
        triggerData = { datetime: document.getElementById('jobDatetime').value };
    }

    let actionData = {};
    if (actionType === 'shell')      actionData = { command };
    else if (actionType === 'notify') actionData = { title: name, body: command };
    else if (actionType === 'agent_task') actionData = { message: command };

    const r = await apiFetch('/api/scheduler/jobs', {
        method: 'POST',
        body: JSON.stringify({
            name,
            trigger_type: triggerType,
            trigger_data: triggerData,
            action_type: actionType,
            action_data: actionData,
        }),
    });

    if (r.ok) {
        phase2Output('schedulerCreateOutput', `✅ Job created: ${r.data.id}`);
        schedulerLoadJobs();
    } else {
        phase2Output('schedulerCreateOutput', '❌ ' + (r.data.detail || JSON.stringify(r.data)));
    }
}

async function schedulerLoadJobs() {
    const r = await apiFetch('/api/scheduler/jobs');
    const container = document.getElementById('schedulerJobsList');
    if (!container) return;

    if (!r.ok) {
        container.innerHTML = `<p style="color:var(--text-muted);padding:1rem">Error: ${r.data.detail || 'Failed'}</p>`;
        return;
    }

    const jobs = r.data.jobs || [];
    if (!jobs.length) {
        container.innerHTML = '<p style="color:var(--text-muted);text-align:center;padding:2rem">No jobs scheduled</p>';
        return;
    }

    const rows = jobs.map(j => `
        <tr>
            <td>${escapeHtml(j.name)}</td>
            <td>${escapeHtml(j.trigger_type)}</td>
            <td>${escapeHtml(j.action_type)}</td>
            <td><span class="job-badge ${j.enabled ? 'enabled' : 'disabled'}">${j.enabled ? 'ON' : 'OFF'}</span></td>
            <td>${j.next_run ? new Date(j.next_run).toLocaleString() : '—'}</td>
            <td>${j.run_count}</td>
            <td>
                <div class="job-actions">
                    <button class="job-action-btn" onclick="schedulerRunNow('${j.id}')">▶ Run</button>
                    <button class="job-action-btn danger" onclick="schedulerDelete('${j.id}')">✕ Del</button>
                </div>
            </td>
        </tr>
    `).join('');

    container.innerHTML = `
        <table class="phase2-table">
            <thead><tr>
                <th>Name</th><th>Trigger</th><th>Action</th>
                <th>Status</th><th>Next Run</th><th>Runs</th><th>Actions</th>
            </tr></thead>
            <tbody>${rows}</tbody>
        </table>`;
}

async function schedulerRunNow(id) {
    const r = await apiFetch(`/api/scheduler/jobs/${id}/run`, { method: 'POST' });
    if (r.ok) {
        showToast('Job triggered', 'success');
        setTimeout(schedulerLoadJobs, 1000);
    } else {
        showToast('Failed to trigger job: ' + (r.data.detail || ''), 'error');
    }
}

async function schedulerDelete(id) {
    if (!confirm('Delete this job?')) return;
    const r = await apiFetch(`/api/scheduler/jobs/${id}`, { method: 'DELETE' });
    if (r.ok) schedulerLoadJobs();
}

// Page load trigger
document.addEventListener('DOMContentLoaded', () => {
    // Auto-load scheduler on page switch
    document.querySelectorAll('.nav-item').forEach(btn => {
        btn.addEventListener('click', () => {
            const page = btn.dataset.page;
            if (page === 'scheduler') schedulerLoadJobs();
            if (page === 'knowledge') { kbLoadNotes(); kbLoadProjects(); }
        });
    });
});

// ── Knowledge Base ───────────────────────────────────────────────────────────

let _kbCurrentNoteId = null;

async function kbLoadNotes() {
    const project = document.getElementById('kbProjectFilter')?.value || '';
    const r = await apiFetch(`/api/kb/notes?project=${encodeURIComponent(project)}&limit=100`);
    const container = document.getElementById('kbNotesList');
    if (!container) return;

    if (!r.ok) { container.innerHTML = '<p style="color:var(--text-muted)">Error loading notes</p>'; return; }
    const notes = r.data.notes || [];

    if (!notes.length) {
        container.innerHTML = '<p style="color:var(--text-muted);text-align:center;padding:1rem">No notes yet. Create one!</p>';
        return;
    }

    container.innerHTML = notes.map(n => `
        <div class="kb-note-item ${n.id === _kbCurrentNoteId ? 'active' : ''}" onclick="kbOpenNote('${n.id}')">
            <div class="kb-note-item-title">${escapeHtml(n.title)}</div>
            <div class="kb-note-item-meta">
                ${(n.tags || []).map(t => `<span class="kb-note-tag">${escapeHtml(t)}</span>`).join('')}
                <span>${n.word_count || 0} words</span>
            </div>
        </div>
    `).join('');
}

async function kbLoadProjects() {
    const r = await apiFetch('/api/kb/projects');
    const sel = document.getElementById('kbProjectFilter');
    if (!sel || !r.ok) return;
    const projects = r.data.projects || [];
    sel.innerHTML = '<option value="">All Projects</option>' +
        projects.map(p => `<option value="${escapeHtml(p.project)}">${escapeHtml(p.project)} (${p.note_count})</option>`).join('');
}

async function kbOpenNote(id) {
    const r = await apiFetch(`/api/kb/notes/${id}`);
    if (!r.ok) return;
    const note = r.data;
    _kbCurrentNoteId = note.id;

    document.getElementById('kbEditorEmpty').style.display = 'none';
    const active = document.getElementById('kbEditorActive');
    active.style.display = 'flex';

    document.getElementById('kbNoteTitle').value   = note.title || '';
    document.getElementById('kbNoteContent').value = note.content || '';
    document.getElementById('kbNoteTags').value    = (note.tags || []).join(', ');
    document.getElementById('kbNoteProject').value = note.project || '';

    kbLoadNotes(); // refresh active state
}

function kbNewNote() {
    _kbCurrentNoteId = null;
    document.getElementById('kbEditorEmpty').style.display = 'none';
    const active = document.getElementById('kbEditorActive');
    active.style.display = 'flex';
    document.getElementById('kbNoteTitle').value   = '';
    document.getElementById('kbNoteContent').value = '';
    document.getElementById('kbNoteTags').value    = '';
    document.getElementById('kbNoteProject').value = '';
}

async function kbSaveNote() {
    const title   = document.getElementById('kbNoteTitle').value.trim();
    const content = document.getElementById('kbNoteContent').value;
    const tags    = document.getElementById('kbNoteTags').value.split(',').map(t => t.trim()).filter(Boolean);
    const project = document.getElementById('kbNoteProject').value.trim();

    if (!title) { showToast('Title is required', 'error'); return; }

    let r;
    if (_kbCurrentNoteId) {
        r = await apiFetch(`/api/kb/notes/${_kbCurrentNoteId}`, {
            method: 'PUT',
            body: JSON.stringify({ title, content, tags, project }),
        });
    } else {
        r = await apiFetch('/api/kb/notes', {
            method: 'POST',
            body: JSON.stringify({ title, content, tags, project }),
        });
        if (r.ok) _kbCurrentNoteId = r.data.id;
    }

    if (r.ok) {
        showToast('Note saved ✓', 'success');
        kbLoadNotes();
        kbLoadProjects();
    } else {
        showToast('Failed: ' + (r.data.detail || 'Error'), 'error');
    }
}

async function kbDeleteNote() {
    if (!_kbCurrentNoteId || !confirm('Delete this note?')) return;
    const r = await apiFetch(`/api/kb/notes/${_kbCurrentNoteId}`, { method: 'DELETE' });
    if (r.ok) {
        _kbCurrentNoteId = null;
        document.getElementById('kbEditorEmpty').style.display = '';
        document.getElementById('kbEditorActive').style.display = 'none';
        kbLoadNotes();
    }
}

async function kbShowBacklinks() {
    if (!_kbCurrentNoteId) return;
    const r = await apiFetch(`/api/kb/notes/${_kbCurrentNoteId}/backlinks`);
    if (r.ok) {
        const links = r.data.backlinks || [];
        showToast(links.length ? `${links.length} backlinks: ${links.map(l => l.title).join(', ')}` : 'No backlinks found');
    }
}

async function kbSearchNotes() {
    const q = document.getElementById('kbSearch')?.value?.trim();
    if (!q) { kbLoadNotes(); return; }
    const r = await apiFetch(`/api/kb/search?q=${encodeURIComponent(q)}&limit=30`);
    const container = document.getElementById('kbNotesList');
    if (!container || !r.ok) return;
    const notes = r.data.results || [];
    if (!notes.length) { container.innerHTML = '<p style="color:var(--text-muted);text-align:center;padding:1rem">No results</p>'; return; }
    container.innerHTML = notes.map(n => `
        <div class="kb-note-item" onclick="kbOpenNote('${n.id}')">
            <div class="kb-note-item-title">${escapeHtml(n.title)}</div>
            <div class="kb-note-item-meta">${n.snippet ? escapeHtml(n.snippet.slice(0, 80)) + '...' : ''}</div>
        </div>
    `).join('');
}

// ── Plugin: VS Code ───────────────────────────────────────────────────────────

async function pluginVscodeOpen() {
    const path = document.getElementById('vscodePath')?.value?.trim();
    if (!path) { phase2Output('vscodeOutput', '⚠️ Path required'); return; }
    const line = parseInt(document.getElementById('vscodeLine')?.value) || null;
    const new_window = document.getElementById('vscodeNewWindow')?.checked || false;

    const r = await apiFetch('/api/plugin/vscode/open', {
        method: 'POST',
        body: JSON.stringify({ path, line, new_window }),
    });
    phase2Output('vscodeOutput', r.ok ? '✅ ' + r.data.message : '❌ ' + (r.data.detail || 'Error'));
}

// ── Plugin: Docker ───────────────────────────────────────────────────────────

async function dockerList(type = 'containers', all = false) {
    const r = await apiFetch(`/api/plugin/docker/list?list_type=${type}&all=${all}`);
    const container = document.getElementById('dockerList');
    if (!container) return;

    if (!r.ok) { container.innerHTML = `<p style="padding:0.75rem;color:var(--text-muted)">Error: ${r.data.detail || 'Docker not available'}</p>`; return; }

    const items = r.data.items || [];
    if (!items.length) { container.innerHTML = `<p style="padding:0.75rem;color:var(--text-muted)">No ${type} found</p>`; return; }

    const keys = Object.keys(items[0]).slice(0, 6);
    const rows = items.map(item => `<tr>${keys.map(k => `<td>${escapeHtml(String(item[k] || ''))}</td>`).join('')}</tr>`).join('');
    container.innerHTML = `<table class="phase2-table"><thead><tr>${keys.map(k => `<th>${k}</th>`).join('')}</tr></thead><tbody>${rows}</tbody></table>`;
}

async function dockerAction() {
    const container = document.getElementById('dockerContainer')?.value?.trim();
    const action    = document.getElementById('dockerAction')?.value;
    const r = await apiFetch('/api/plugin/docker/action', {
        method: 'POST',
        body: JSON.stringify({ action, container }),
    });
    phase2Output('dockerOutput', r.ok ? '✅ ' + r.data.message : '❌ ' + (r.data.detail || 'Error'));
    if (r.ok) dockerList();
}

async function dockerGetLogs() {
    const container = document.getElementById('dockerLogsId')?.value?.trim();
    const tail      = parseInt(document.getElementById('dockerLogsTail')?.value) || 50;
    if (!container) { phase2Output('dockerOutput', '⚠️ Container name required'); return; }
    const r = await apiFetch(`/api/plugin/docker/logs?container=${encodeURIComponent(container)}&tail=${tail}`);
    phase2Output('dockerOutput', r.ok ? r.data.logs : '❌ ' + (r.data.detail || 'Error'));
}

// ── Plugin: Package Manager ───────────────────────────────────────────────────

async function pkgRun() {
    const manager  = document.getElementById('pkgManager')?.value;
    const action   = document.getElementById('pkgAction')?.value;
    const pkg      = document.getElementById('pkgName')?.value?.trim();
    const dry_run  = document.getElementById('pkgDryRun')?.checked || false;

    phase2Output('pkgOutput', `Running: ${manager} ${action} ${pkg}...`);
    const r = await apiFetch('/api/plugin/packages', {
        method: 'POST',
        body: JSON.stringify({ manager, action, package: pkg, dry_run }),
    });
    if (r.ok) {
        const out = r.data.stdout || r.data.stderr || JSON.stringify(r.data);
        phase2Output('pkgOutput', out);
    } else {
        phase2Output('pkgOutput', '❌ ' + (r.data.detail || 'Error'));
    }
}

// ── Plugin: HTTP Tester ──────────────────────────────────────────────────────

async function httpSend() {
    const url    = document.getElementById('httpUrl')?.value?.trim();
    const method = document.getElementById('httpMethod')?.value || 'GET';
    if (!url) { phase2Output('httpResponse', '⚠️ URL required'); return; }

    let headers = {}, json_body = null;
    try {
        const hText = document.getElementById('httpHeaders')?.value?.trim();
        if (hText) headers = JSON.parse(hText);
    } catch { phase2Output('httpResponse', '❌ Invalid headers JSON'); return; }

    try {
        const bText = document.getElementById('httpBody')?.value?.trim();
        if (bText && method !== 'GET') json_body = JSON.parse(bText);
    } catch { phase2Output('httpResponse', '❌ Invalid body JSON'); return; }

    phase2Output('httpResponse', 'Sending...');
    const r = await apiFetch('/api/plugin/http', {
        method: 'POST',
        body: JSON.stringify({ url, method, headers, json_body }),
    });

    if (r.ok) {
        const d = r.data;
        const summary = `HTTP ${d.status_code} — ${d.elapsed_ms}ms\n\n${JSON.stringify(d.body, null, 2)}`;
        phase2Output('httpResponse', summary);
    } else {
        phase2Output('httpResponse', '❌ ' + (r.data.detail || 'Request failed'));
    }
}

// ── Plugin: SQLite ───────────────────────────────────────────────────────────

async function sqliteExec() {
    const db  = document.getElementById('sqliteDb')?.value?.trim();
    const sql = document.getElementById('sqliteQuery')?.value?.trim();
    if (!db)  { phase2Output('sqliteOutput', '⚠️ Database path required'); return; }
    if (!sql) { phase2Output('sqliteOutput', '⚠️ SQL query required'); return; }

    const r = await apiFetch('/api/plugin/sqlite/query', {
        method: 'POST',
        body: JSON.stringify({ database: db, sql }),
    });
    if (r.ok) {
        const d = r.data;
        if (d.rows && d.rows.length) {
            // Render as table
            const keys = Object.keys(d.rows[0]);
            const rows = d.rows.map(row => `<tr>${keys.map(k => `<td>${escapeHtml(String(row[k] ?? ''))}</td>`).join('')}</tr>`).join('');
            document.getElementById('sqliteOutput').innerHTML =
                `<table class="phase2-table"><thead><tr>${keys.map(k => `<th>${escapeHtml(k)}</th>`).join('')}</tr></thead><tbody>${rows}</tbody></table>`;
        } else {
            phase2Output('sqliteOutput', `✅ ${d.message || `${d.affected} rows affected`}`);
        }
    } else {
        phase2Output('sqliteOutput', '❌ ' + (r.data.detail || 'Error'));
    }
}

async function sqliteTables() {
    const db = document.getElementById('sqliteDb')?.value?.trim();
    if (!db) { phase2Output('sqliteOutput', '⚠️ Database path required'); return; }

    const r = await apiFetch(`/api/plugin/sqlite/tables?database=${encodeURIComponent(db)}`);
    if (r.ok) {
        const tables = r.data.tables || [];
        const schemas = r.data.schemas || {};
        const lines = tables.map(t => {
            const cols = (schemas[t] || []).map(c => `  ${c.name} (${c.type})`).join('\n');
            return `📋 ${t}:\n${cols}`;
        });
        phase2Output('sqliteOutput', lines.join('\n\n') || 'No tables found');
    } else {
        phase2Output('sqliteOutput', '❌ ' + (r.data.detail || 'Error'));
    }
}

// ── Helper: showToast (if not defined elsewhere) ─────────────────────────────

if (typeof showToast === 'undefined') {
    window.showToast = function(message, type = 'info') {
        const toast = document.createElement('div');
        toast.style.cssText = `
            position:fixed;bottom:24px;right:24px;z-index:9999;
            padding:0.75rem 1.25rem;border-radius:8px;
            font-size:0.85rem;font-weight:600;
            background:${type === 'success' ? 'rgba(0,255,128,0.15)' : type === 'error' ? 'rgba(255,79,79,0.15)' : 'rgba(0,212,255,0.15)'};
            border:1px solid ${type === 'success' ? '#00ff80' : type === 'error' ? '#ff4f4f' : '#00d4ff'};
            color:${type === 'success' ? '#00ff80' : type === 'error' ? '#ff4f4f' : '#00d4ff'};
            box-shadow:0 4px 20px rgba(0,0,0,0.4);
            animation:slideInRight 0.3s ease;
        `;
        toast.textContent = message;
        document.body.appendChild(toast);
        setTimeout(() => toast.remove(), 3500);
    };
}

if (typeof escapeHtml === 'undefined') {
    window.escapeHtml = function(str) {
        return String(str)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;');
    };
}


// ═════════════════════════════════════════════════════════════════════════════
// Voice & Audio Intelligence (Phase 3)
// ═════════════════════════════════════════════════════════════════════════════

async function voiceLoadStatus() {
    const r = await apiFetch('/api/voice/status');
    if (!r.ok) return;
    const stt = r.data.stt;
    const tts = r.data.tts;

    let html = '';
    if (stt.available) {
        const eng = stt.faster_whisper ? 'faster-whisper' : 'openai-whisper';
        html += `<span class="job-badge enabled">STT: ${eng} ✓</span>`;
    } else {
        html += `<span class="job-badge disabled">STT: Not installed</span>`;
    }

    if (tts.available) {
        let engs = [];
        if (tts.pyttsx3) engs.push('pyttsx3');
        if (tts.espeak) engs.push('espeak');
        if (tts.festival) engs.push('festival');
        html += `<span class="job-badge enabled">TTS: ${engs.join(', ')} ✓</span>`;
    } else {
        html += `<span class="job-badge disabled">TTS: Not installed</span>`;
    }

    const badges = document.getElementById('voiceStatusBadges');
    if (badges) badges.innerHTML = html;
}

// Check status on load if page exists
if (document.getElementById('page-voice')) {
    setTimeout(voiceLoadStatus, 1500);
}

function voiceSwitchTab(tabId, btn) {
    document.querySelectorAll('.phase2-tab-panel[id^="voice-"]').forEach(el => el.style.display = 'none');
    document.getElementById('voice-' + tabId).style.display = 'block';

    const btns = document.getElementById('voiceTabs').querySelectorAll('.phase2-tab');
    btns.forEach(b => b.classList.remove('active'));
    btn.classList.add('active');

    if (tabId === 'library' && document.getElementById('audioLibList').innerHTML === '—') {
        audioLibBrowse();
    }
}

// ── Transcribe (Single File) ──
function voiceHandleFileSelect(input) {
    if (input.files && input.files[0]) {
        document.getElementById('voiceFilePath').value = '';
        const name = input.files[0].name;
        document.querySelector('.voice-drop-text').textContent = `Selected: ${name}`;
    }
}

async function voiceTranscribeFile() {
    const fileInput = document.getElementById('voiceFileUpload');
    const pathInput = document.getElementById('voiceFilePath').value.trim();
    const model = document.getElementById('voiceModel').value;
    const lang = document.getElementById('voiceLang').value.trim() || null;
    const saveTo = document.getElementById('voiceSaveTo').value.trim() || null;

    const btn = document.getElementById('voiceTranscribeBtn');
    btn.disabled = true;
    btn.innerHTML = '<span class="typing-indicator"><span></span><span></span><span></span></span> Transcribing...';

    document.getElementById('voiceTranscriptWrap').style.display = 'none';

    try {
        let r;
        if (pathInput) {
            // Local file path
            r = await apiFetch('/api/voice/transcribe', {
                method: 'POST',
                body: JSON.stringify({ path: pathInput, model, language: lang, save_to: saveTo })
            });
        } else if (fileInput.files && fileInput.files[0]) {
            // File upload
            const fd = new FormData();
            fd.append('file', fileInput.files[0]);
            fd.append('model', model);
            if (lang) fd.append('language', lang);

            const req = await fetch('/api/voice/transcribe-upload', {
                method: 'POST',
                body: fd
            });
            const data = await req.json();
            r = { ok: req.ok, data };
        } else {
            showToast('Please provide a file or path', 'error');
            return;
        }

        if (r.ok) {
            const d = r.data;
            document.getElementById('voiceTranscriptMeta').innerHTML = `
                <span>${d.duration_s}s • ${d.language} • ${d.model}</span>
                <span>${d.segments} segments</span>
            `;
            document.getElementById('voiceTranscript').textContent = d.transcript;
            document.getElementById('voiceTranscriptWrap').style.display = 'block';
            if (d.saved_to) showToast(`Saved to ${d.saved_to}`, 'success');
        } else {
            showToast('Transcription failed: ' + (r.data.detail || 'Error'), 'error');
        }
    } finally {
        btn.disabled = false;
        btn.innerHTML = '🎧 Transcribe';
    }
}

function voiceCopyTranscript() {
    const txt = document.getElementById('voiceTranscript').textContent;
    if (txt) {
        navigator.clipboard.writeText(txt);
        showToast('Transcript copied to clipboard');
    }
}

function voiceSpeakTranscript() {
    const txt = document.getElementById('voiceTranscript').textContent;
    if (txt) {
        document.getElementById('ttsSpeakText').value = txt;
        document.getElementById('voiceTabs').querySelectorAll('.phase2-tab')[2].click();
        ttsSpeak();
    }
}

// ── Batch Transcribe ──
async function voiceBatchTranscribe() {
    const path = document.getElementById('voiceBatchPath').value.trim();
    if (!path) { showToast('Directory path required', 'error'); return; }

    const output_dir = document.getElementById('voiceBatchOutputDir').value.trim() || null;
    const model = document.getElementById('voiceBatchModel').value;
    const language = document.getElementById('voiceBatchLang').value.trim() || null;
    const recursive = document.getElementById('voiceBatchRecursive').checked;

    const out = document.getElementById('voiceBatchOutput');
    out.innerHTML = 'Starting batch transcription...\nDepending on file count and length, this may take a while.\n';

    const r = await apiFetch('/api/voice/batch-transcribe', {
        method: 'POST',
        body: JSON.stringify({ path, model, language, recursive, output_dir })
    });

    if (r.ok) {
        const d = r.data;
        let html = `✅ Transcribed ${d.transcribed}/${d.total} files.\n\n`;
        (d.files || []).forEach(f => {
            if (f.transcript) {
                html += `✓ ${f.file.split('/').pop()} -> ${f.transcript.split('/').pop()} (${f.duration_s}s)\n`;
            } else {
                html += `❌ ${f.file.split('/').pop()} -> Error: ${f.error}\n`;
            }
        });
        out.innerHTML = html;
    } else {
        out.innerHTML = '❌ ' + (r.data.detail || 'Failed');
    }
}

// ── Text to Speech ──
async function ttsSpeak() {
    const text = document.getElementById('ttsSpeakText').value.trim();
    if (!text) { showToast('Text is required', 'error'); return; }

    const rate = parseInt(document.getElementById('ttsSpeakRate').value) || 175;
    const volume = parseFloat(document.getElementById('ttsSpeakVolume').value) || 1.0;
    const voice = document.getElementById('ttsSpeakVoice').value.trim();

    phase2Output('ttsSpeakResult', 'Speaking...');
    const r = await apiFetch('/api/voice/speak', {
        method: 'POST',
        body: JSON.stringify({ text, rate, volume, voice })
    });

    if (r.ok) {
        phase2Output('ttsSpeakResult', `✅ Finished speaking via ${r.data.engine}.`);
    } else {
        phase2Output('ttsSpeakResult', '❌ ' + (r.data.detail || 'Error'));
    }
}

async function ttsSaveFile() {
    const text = document.getElementById('ttsSaveText').value.trim();
    if (!text) { showToast('Text is required', 'error'); return; }

    const output = document.getElementById('ttsSaveOutput').value.trim() || null;
    const rate = parseInt(document.getElementById('ttsSaveRate').value) || 175;
    const voice = document.getElementById('ttsSaveVoice').value.trim();

    phase2Output('ttsSaveResult', 'Rendering audio...');
    const r = await apiFetch('/api/voice/save-speech', {
        method: 'POST',
        body: JSON.stringify({ text, output, rate, voice })
    });

    if (r.ok) {
        phase2Output('ttsSaveResult', `✅ Saved to ${r.data.path} (${r.data.size} bytes) via ${r.data.engine}.`);
    } else {
        phase2Output('ttsSaveResult', '❌ ' + (r.data.detail || 'Error'));
    }
}

// ── Audio Library ──
async function audioLibBrowse() {
    const path = document.getElementById('audioLibPath').value.trim() || '~/Music';
    const recursive = document.getElementById('audioLibRecursive').checked;
    const include_video = document.getElementById('audioLibIncVideo').checked;

    const container = document.getElementById('audioLibList');
    container.innerHTML = '<p style="color:var(--text-muted);padding:1rem">Searching...</p>';
    document.getElementById('audioInfoPanel').style.display = 'none';

    const r = await apiFetch('/api/voice/list-audio', {
        method: 'POST',
        body: JSON.stringify({ path, recursive, include_video, include_audio: true })
    });

    if (r.ok) {
        const files = r.data.files || [];
        if (!files.length) {
            container.innerHTML = '<p style="color:var(--text-muted);padding:1rem">No media files found.</p>';
            return;
        }

        container.innerHTML = files.map(f => {
            const sizeMB = (f.size / 1024 / 1024).toFixed(1);
            const icon = f.type === 'video' ? '🎬' : '🎵';
            return `
                <div class="voice-lib-item" onclick="audioLibInfo('${escapeHtml(f.path)}')">
                    <div class="vli-title" title="${escapeHtml(f.name)}">${icon} ${escapeHtml(f.name)}</div>
                    <div class="vli-meta">${sizeMB} MB • ${f.modified.split('T')[0]}</div>
                </div>
            `;
        }).join('');
    } else {
        container.innerHTML = `<p style="color:var(--danger);padding:1rem">${escapeHtml(r.data.detail || 'Error')}</p>`;
    }
}

async function audioLibInfo(filePath) {
    document.getElementById('audioInfoPanel').style.display = 'block';
    const content = document.getElementById('audioInfoContent');
    content.innerHTML = '<p style="color:var(--text-muted);font-size:0.85rem">Loading metadata...</p>';

    const r = await apiFetch('/api/voice/audio-info', {
        method: 'POST',
        body: JSON.stringify({ path: filePath })
    });

    if (r.ok) {
        const d = r.data;
        const dur = d.duration_seconds ? `${Math.floor(d.duration_seconds / 60)}:${String(Math.floor(d.duration_seconds % 60)).padStart(2, '0')}` : '?';
        const sizeMB = d.size_bytes ? (d.size_bytes / 1024 / 1024).toFixed(2) : '?';

        // Tags
        let tagsHtml = '';
        if (d.tags && Object.keys(d.tags).length) {
            tagsHtml = '<div style="margin-top:12px;display:grid;grid-template-columns:1fr 1fr;gap:8px">';
            for (const [k, v] of Object.entries(d.tags)) {
                tagsHtml += `<div><span style="color:var(--text-muted);font-size:0.75rem;text-transform:uppercase">${escapeHtml(k)}</span><br><span style="font-size:0.85rem">${escapeHtml(v)}</span></div>`;
            }
            tagsHtml += '</div>';
        }

        // Streams
        let streamsHtml = '';
        if (d.audio_streams && d.audio_streams.length) {
            streamsHtml += `<div style="margin-top:8px;font-size:0.8rem;color:var(--cyan-soft)">Audio: ${d.audio_streams.map(s => `${s.codec} (${s.sample_rate || '?'}Hz, ${s.channels || '?'}ch)`).join(' | ')}</div>`;
        }
        if (d.video_streams && d.video_streams.length) {
            streamsHtml += `<div style="margin-top:4px;font-size:0.8rem;color:var(--purple)">Video: ${d.video_streams.map(s => `${s.codec} (${s.width}x${s.height}, ${s.fps || '?'}fps)`).join(' | ')}</div>`;
        }

        content.innerHTML = `
            <div style="font-weight:600;font-size:1rem;color:var(--ice);word-break:break-all">${escapeHtml(d.filename)}</div>
            <div style="font-family:var(--mono);font-size:0.8rem;color:var(--text-secondary);margin-top:4px">
                ${dur} • ${sizeMB} MB • ${d.format || '?'} • ${d.bitrate_kbps ? d.bitrate_kbps + ' kbps' : ''}
            </div>
            ${streamsHtml}
            ${tagsHtml}
            <input type="hidden" id="audioInfoPath" value="${escapeHtml(d.path)}">
        `;
    } else {
        content.innerHTML = `<p style="color:var(--danger);font-size:0.85rem">${escapeHtml(r.data.detail || 'Error loading metadata')}</p>`;
    }
}

function audioInfoTranscribe() {
    const path = document.getElementById('audioInfoPath')?.value;
    if (path) {
        document.getElementById('voiceFilePath').value = path;
        document.getElementById('voiceTabs').querySelectorAll('.phase2-tab')[0].click();
        voiceTranscribeFile();
    }
}

function audioInfoSpeak() {
    const text = document.getElementById('audioInfoContent')?.innerText;
    if (text) {
        document.getElementById('ttsSpeakText').value = "Metadata details:\n" + text;
        document.getElementById('voiceTabs').querySelectorAll('.phase2-tab')[2].click();
        ttsSpeak();
    }
}

// ═══════════════════════════════════════════════════════════
// J.A.R.V.I.S. // STARK-TECH VOICE ASSISTANT ENGINE
// ═══════════════════════════════════════════════════════════
let jarvisVoiceEnabled = false;

function getAdaptiveJarvisGreeting() {
    const hour = new Date().getHours();
    let timeGreeting = "Good day";
    if (hour >= 5 && hour < 12) timeGreeting = "Good morning";
    else if (hour >= 12 && hour < 17) timeGreeting = "Good afternoon";
    else timeGreeting = "Good evening";

    return `${timeGreeting}, Boss. JARVIS active. All security zones verified. How may I assist you today?`;
}

const _mainNeuralPlayer = window.AegisVoice ? new window.AegisVoice.NeuralVoicePlayer() : null;
let _companionCfg = { voice_profile: "jarvis", speech_speed: 0.98, dsp_preset: "jarvis_studio" };

function speakJarvis(text) {
    if (_mainNeuralPlayer) {
        setAiState("speaking");
        const pill = document.getElementById("jarvisVoiceToggle");
        const label = document.getElementById("jarvisVoiceLabel");
        if (pill) pill.classList.add("active");
        if (label) label.textContent = "Speaking…";
        _mainNeuralPlayer.onStateChange = (speaking) => {
            if (!speaking) {
                setAiState("idle");
                if (label && jarvisVoiceEnabled) label.textContent = "Voice On";
                else if (label) label.textContent = "Voice";
            }
        };
        _mainNeuralPlayer.speak(text, {
            apiBase: API_BASE,
            profile: _companionCfg.voice_profile || "jarvis",
            speed: _companionCfg.speech_speed || 0.98,
            dsp_preset: _companionCfg.dsp_preset || "jarvis_studio",
        });
        return;
    }

    if (!('speechSynthesis' in window)) return;

    window.speechSynthesis.cancel();
    const utterance = new SpeechSynthesisUtterance(text);

    // Voice tuning for J.A.R.V.I.S. (calm, crisp, intelligent AI pitch)
    utterance.pitch = 0.92;
    utterance.rate = 1.02;
    utterance.volume = 1.0;

    const voices = window.speechSynthesis.getVoices();
    // Prefer crisp British / English male voice for authentic J.A.R.V.I.S. cadence
    const jarvisVoice = voices.find(v =>
        (v.name.includes("Google UK English Male") || v.name.includes("Daniel") || v.name.includes("Oliver") || v.name.includes("Arthur")) && v.lang.startsWith("en")
    ) || voices.find(v => v.lang.includes("en-GB")) || voices.find(v => v.lang.includes("en"));

    if (jarvisVoice) {
        utterance.voice = jarvisVoice;
    }

    utterance.onstart = () => {
        setAiState("speaking");
        const pill = document.getElementById("jarvisVoiceToggle");
        const label = document.getElementById("jarvisVoiceLabel");
        if (pill) pill.classList.add("active");
        if (label) label.textContent = "Speaking…";
    };

    utterance.onend = () => {
        setAiState("idle");
        const label = document.getElementById("jarvisVoiceLabel");
        if (label && jarvisVoiceEnabled) label.textContent = "Voice On";
        else if (label) label.textContent = "Voice";
    };

    utterance.onerror = () => {
        setAiState("idle");
    };

    window.speechSynthesis.speak(utterance);
}

function toggleJarvisVoiceMode(explicitGreeting = false) {
    jarvisVoiceEnabled = !jarvisVoiceEnabled;
    const pill = document.getElementById("jarvisVoiceToggle");
    const label = document.getElementById("jarvisVoiceLabel");

    if (jarvisVoiceEnabled || explicitGreeting) {
        jarvisVoiceEnabled = true;
        if (pill) pill.classList.add("active");
        if (label) label.textContent = "Voice On";
        showToast("🎙️ Voice Feedback Enabled", "info");
        speakJarvis(getAdaptiveJarvisGreeting());
    } else {
        if (pill) pill.classList.remove("active");
        if (label) label.textContent = "Voice";
        if (_mainNeuralPlayer) _mainNeuralPlayer.stop();
        if ('speechSynthesis' in window) window.speechSynthesis.cancel();
        showToast("Voice Feedback Off", "info");
    }
}

// ═══════════════════════════════════════════════════════════
// CONTINUOUS HANDS-FREE VOICE ASSISTANT & COMMAND ENGINE
// ═══════════════════════════════════════════════════════════
let continuousVoiceActive = false;
let continuousRecognition = null;
let speechSilenceTimer = null;

function toggleContinuousHandsFreeVoice() {
    const btn = document.getElementById("jarvisContinuousMicBtn");
    const label = document.getElementById("continuousMicLabel");
    const hudStrip = document.getElementById("jarvisVoiceHudStrip");
    const hudText = document.getElementById("hudVoiceStatusText");
    const liveText = document.getElementById("hudLiveText");

    if (!continuousVoiceActive) {
        startContinuousVoice();
    } else {
        stopContinuousVoice();
    }
}

function startContinuousVoice() {
    const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SpeechRecognition) {
        showToast("Web Speech API not supported in this browser. Please use Chrome/Edge.", "error");
        return;
    }

    if (!jarvisVoiceEnabled) {
        toggleJarvisVoiceMode(true);
    }

    continuousRecognition = new SpeechRecognition();
    continuousRecognition.continuous = true;
    continuousRecognition.interimResults = true;
    continuousRecognition.lang = "en-US";

    const btn = document.getElementById("jarvisContinuousMicBtn");
    const label = document.getElementById("continuousMicLabel");
    const hudStrip = document.getElementById("jarvisVoiceHudStrip");
    const hudText = document.getElementById("hudVoiceStatusText");

    continuousRecognition.onstart = () => {
        continuousVoiceActive = true;
        if (btn) btn.classList.add("recording");
        if (label) label.textContent = "LISTENING (HANDS-FREE)";
        if (hudStrip) hudStrip.classList.add("listening");
        if (hudText) hudText.textContent = "J.A.R.V.I.S. VOICE: LISTENING…";
        setAiState("listening");
    };

    continuousRecognition.onresult = (event) => {
        let finalTranscript = "";
        let interimTranscript = "";

        for (let i = event.resultIndex; i < event.results.length; i++) {
            const transcript = event.results[i][0].transcript;
            if (event.results[i].isFinal) {
                finalTranscript += transcript;
            } else {
                interimTranscript += transcript;
            }
        }

        const currentSpeech = (finalTranscript || interimTranscript).trim();
        const liveEl = document.getElementById("hudLiveText");
        if (liveEl && currentSpeech) {
            liveEl.textContent = `"${currentSpeech}"`;
        }

        const inputEl = document.getElementById("chatInput");
        if (inputEl && currentSpeech) {
            inputEl.value = currentSpeech;
        }

        // Voice Command Interception for Approval/Rejection
        const lowerSpeech = currentSpeech.toLowerCase();
        if (lowerSpeech.includes("execute") || lowerSpeech.includes("approve") || lowerSpeech.includes("confirm") || lowerSpeech.includes("run plan")) {
            const approveBtn = document.querySelector(".btn-approve-plan");
            if (approveBtn) {
                speakJarvis("Executing plan now, Boss.");
                approveBtn.click();
                if (inputEl) inputEl.value = "";
                return;
            }
        }
        if (lowerSpeech.includes("cancel") || lowerSpeech.includes("reject") || lowerSpeech.includes("abort")) {
            const rejectBtn = document.querySelector(".btn-reject-plan");
            if (rejectBtn) {
                speakJarvis("Plan aborted, Boss.");
                rejectBtn.click();
                if (inputEl) inputEl.value = "";
                return;
            }
        }

        // Auto-send directive after brief silence (1.4 seconds)
        if (finalTranscript.trim().length > 3) {
            clearTimeout(speechSilenceTimer);
            speechSilenceTimer = setTimeout(() => {
                const form = document.getElementById("chatForm");
                if (form) {
                    form.dispatchEvent(new Event("submit", { cancelable: true, bubbles: true }));
                }
            }, 1400);
        }
    };

    continuousRecognition.onerror = (e) => {
        console.warn("Speech error:", e.error);
    };

    continuousRecognition.onend = () => {
        if (continuousVoiceActive) {
            // Automatically restart to keep voice listening hands-free
            setTimeout(() => {
                if (continuousVoiceActive && continuousRecognition) {
                    try { continuousRecognition.start(); } catch (err) {}
                }
            }, 400);
        }
    };

    try {
        continuousRecognition.start();
    } catch (e) {
        console.error("Failed to start speech recognition:", e);
    }
}

function stopContinuousVoice() {
    continuousVoiceActive = false;
    if (continuousRecognition) {
        continuousRecognition.stop();
        continuousRecognition = null;
    }
    clearTimeout(speechSilenceTimer);

    const btn = document.getElementById("jarvisContinuousMicBtn");
    const label = document.getElementById("continuousMicLabel");
    const hudStrip = document.getElementById("jarvisVoiceHudStrip");
    const hudText = document.getElementById("hudVoiceStatusText");
    const liveText = document.getElementById("hudLiveText");

    if (btn) btn.classList.remove("recording");
    if (label) label.textContent = "START HANDS-FREE VOICE MODE";
    if (hudStrip) hudStrip.classList.remove("listening");
    if (hudText) hudText.textContent = "J.A.R.V.I.S. VOICE ASSISTANT: READY";
    if (liveText) liveText.textContent = '"Awaiting your voice command..."';
    setAiState("idle");
    showToast("Hands-free voice mode paused", "info");
}

// ═══════════════════════════════════════════════════════════
// COMPANION VOICE STUDIO & CUSTOM WAKE-WORD ENROLLMENT
// ═══════════════════════════════════════════════════════════
const _wakeRecordedSamples = [null, null, null, null];
let _wakeNoiseBlob = null;
let _neuralPollTimer = null;

async function loadCompanionVoiceSettings() {
    try {
        const res = await fetch(`${API_BASE}/api/voice/companion/status`);
        if (!res.ok) return;
        const data = await res.json();
        const cfg = data.config || {};
        _companionCfg = { ..._companionCfg, ...cfg };

        const profEl = document.getElementById("cmpVoiceProfile");
        const actEl = document.getElementById("cmpActivationMode");
        const dspEl = document.getElementById("cmpDspPreset");
        const spdEl = document.getElementById("cmpSpeechSpeed");
        const spdVal = document.getElementById("cmpSpeedVal");
        if (profEl && cfg.voice_profile) profEl.value = cfg.voice_profile;
        if (actEl && cfg.activation_mode) actEl.value = cfg.activation_mode;
        if (dspEl && cfg.dsp_preset) dspEl.value = cfg.dsp_preset;
        if (spdEl && cfg.speech_speed) {
            spdEl.value = cfg.speech_speed;
            if (spdVal) spdVal.textContent = Number(cfg.speech_speed).toFixed(2);
        }

        _renderNeuralStatus(data.neural_tts || {});
        _renderWakeWordStatus(data.wake_word || {});
    } catch {}
}

function _renderNeuralStatus(ntts) {
    const badge = document.getElementById("neuralPackBadge");
    const statusTxt = document.getElementById("neuralPackStatusText");
    const dlBtn = document.getElementById("downloadNeuralPackBtn");
    if (!badge || !statusTxt) return;

    const dl = ntts.download || {};
    if (ntts.neural_pack_installed) {
        badge.textContent = "Kokoro-82M Neural Active";
        badge.style.color = "#6ee7b7";
        statusTxt.textContent = "✅ Specialized neural voice engine ready (local offline ONNX).";
        if (dlBtn) dlBtn.style.display = "none";
        if (_neuralPollTimer) { clearInterval(_neuralPollTimer); _neuralPollTimer = null; }
    } else if (dl.status === "downloading") {
        badge.textContent = `Downloading ${dl.progress_pct || 0}%`;
        statusTxt.textContent = `Downloading ${dl.current_file || "neural model"} (${dl.progress_pct || 0}%)…`;
        if (dlBtn) dlBtn.disabled = true;
    } else if (dl.status === "error") {
        badge.textContent = "Download Error";
        statusTxt.textContent = `❌ Neural pack download failed: ${dl.error}`;
        if (dlBtn) dlBtn.disabled = false;
        if (_neuralPollTimer) { clearInterval(_neuralPollTimer); _neuralPollTimer = null; }
    } else {
        badge.textContent = "Fallback Voice Active";
        badge.style.color = "#fcd34d";
        statusTxt.textContent = "Download the Kokoro-82M Neural Voice Pack (~120 MB) for authentic JARVIS-grade human voice.";
        if (dlBtn) { dlBtn.style.display = ""; dlBtn.disabled = false; }
    }
}

function _renderWakeWordStatus(ww) {
    const el = document.getElementById("wwStatusText");
    const phraseEl = document.getElementById("wwPhraseInput");
    const sensEl = document.getElementById("wwSensitivity");
    if (!el) return;
    if (ww.enrolled && ww.profile) {
        if (phraseEl) phraseEl.value = ww.profile.phrase || "hey aegis";
        if (sensEl && ww.profile.sensitivity) sensEl.value = ww.profile.sensitivity;
        const aliases = (ww.profile.aliases || []).join(", ");
        const cons = Math.round((ww.profile.consistency || 0) * 100);
        el.textContent = `✅ Enrolled "${ww.profile.phrase}" (${ww.template_count} samples, ${cons}% consistency). Aliases: ${aliases}`;
    } else {
        el.textContent = "Not enrolled yet. Record 4 samples of your wake word above and click Enroll.";
    }
}

async function recordWakeSample(idx) {
    if (!window.AegisVoice?.recordWavSample) return;
    const btn = document.getElementById(`wwRecBtn${idx}`);
    const meter = document.getElementById("wwMeterFill");
    if (btn) { btn.disabled = true; btn.textContent = "🔴 Speaking…"; }
    try {
        const blob = await window.AegisVoice.recordWavSample(1800, (lvl) => {
            if (meter) meter.style.width = `${Math.round(lvl * 100)}%`;
        });
        _wakeRecordedSamples[idx] = blob;
        if (btn) btn.textContent = `✅ Sample ${idx + 1}`;
        showToast(`Recorded wake sample ${idx + 1}`, "success");
    } catch (err) {
        if (btn) btn.textContent = `🎙 Sample ${idx + 1}`;
        showToast(`Mic error: ${err.message}`, "error");
    } finally {
        if (btn) btn.disabled = false;
        if (meter) meter.style.width = "0%";
    }
}

async function recordWakeNoise() {
    if (!window.AegisVoice?.recordWavSample) return;
    const btn = document.getElementById("wwNoiseBtn");
    const meter = document.getElementById("wwMeterFill");
    if (btn) { btn.disabled = true; btn.textContent = "🔴 Stay quiet…"; }
    try {
        _wakeNoiseBlob = await window.AegisVoice.recordWavSample(1800, (lvl) => {
            if (meter) meter.style.width = `${Math.round(lvl * 100)}%`;
        });
        if (btn) btn.textContent = "✅ Noise Calibrated";
        showToast("Room ambient noise calibrated", "success");
    } catch (err) {
        if (btn) btn.textContent = "🔇 Room Noise";
        showToast(`Mic error: ${err.message}`, "error");
    } finally {
        if (btn) btn.disabled = false;
        if (meter) meter.style.width = "0%";
    }
}

// Wire Voice Feedback Toggle & Companion Studio
document.addEventListener("DOMContentLoaded", () => {
    const toggleBtn = document.getElementById("jarvisVoiceToggle");
    const contBtn = document.getElementById("jarvisContinuousMicBtn");
    const cmpBtn = document.getElementById("companionModeBtn");

    if (toggleBtn) toggleBtn.addEventListener("click", () => toggleJarvisVoiceMode());
    if (contBtn) contBtn.addEventListener("click", () => toggleContinuousHandsFreeVoice());
    if (cmpBtn) {
        cmpBtn.addEventListener("click", () => {
            if (window.aegisDesktop?.enterCompanion) {
                window.aegisDesktop.enterCompanion();
            } else {
                window.open("/companion.html", "aegis_companion", "width=392,height=500");
            }
        });
    }

    const spdEl = document.getElementById("cmpSpeechSpeed");
    const spdVal = document.getElementById("cmpSpeedVal");
    if (spdEl && spdVal) {
        spdEl.addEventListener("input", () => { spdVal.textContent = Number(spdEl.value).toFixed(2); });
    }

    const saveCmpBtn = document.getElementById("saveCompanionVoiceBtn");
    if (saveCmpBtn) {
        saveCmpBtn.addEventListener("click", async () => {
            const payload = {
                voice_profile: document.getElementById("cmpVoiceProfile")?.value || "jarvis",
                activation_mode: document.getElementById("cmpActivationMode")?.value || "wake_word",
                dsp_preset: document.getElementById("cmpDspPreset")?.value || "jarvis_studio",
                speech_speed: parseFloat(document.getElementById("cmpSpeechSpeed")?.value || "0.98"),
            };
            const res = await fetch(`${API_BASE}/api/voice/companion/config`, {
                method: "PUT",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(payload),
            });
            if (res.ok) {
                _companionCfg = await res.json();
                showToast("Companion voice settings saved", "success");
            } else {
                showToast("Failed to save companion settings", "error");
            }
        });
    }

    const audBtn = document.getElementById("auditionVoiceBtn");
    if (audBtn) {
        audBtn.addEventListener("click", () => {
            _companionCfg.voice_profile = document.getElementById("cmpVoiceProfile")?.value || "jarvis";
            _companionCfg.dsp_preset = document.getElementById("cmpDspPreset")?.value || "jarvis_studio";
            _companionCfg.speech_speed = parseFloat(document.getElementById("cmpSpeechSpeed")?.value || "0.98");
            speakJarvis("All systems nominal, Boss. AEGIS neural voice and companion mode are standing by.");
        });
    }

    const dlBtn = document.getElementById("downloadNeuralPackBtn");
    if (dlBtn) {
        dlBtn.addEventListener("click", async () => {
            const res = await fetch(`${API_BASE}/api/voice/neural/download`, { method: "POST" });
            if (res.ok) {
                _renderNeuralStatus(await res.json());
                if (!_neuralPollTimer) {
                    _neuralPollTimer = setInterval(async () => {
                        const st = await fetch(`${API_BASE}/api/voice/neural/status`);
                        if (st.ok) _renderNeuralStatus(await st.json());
                    }, 1000);
                }
            }
        });
    }

    const enrollBtn = document.getElementById("enrollWakeWordBtn");
    if (enrollBtn) {
        enrollBtn.addEventListener("click", async () => {
            const blobs = _wakeRecordedSamples.filter(Boolean);
            if (blobs.length < 2) {
                showToast("Please record at least 2 voice samples (4 recommended).", "error");
                return;
            }
            const phrase = (document.getElementById("wwPhraseInput")?.value || "hey aegis").trim();
            const sensitivity = document.getElementById("wwSensitivity")?.value || "balanced";
            const fd = new FormData();
            blobs.forEach((b, i) => fd.append("samples", b, `sample_${i}.wav`));
            if (_wakeNoiseBlob) fd.append("noise_sample", _wakeNoiseBlob, "noise.wav");

            enrollBtn.disabled = true;
            enrollBtn.textContent = "Enrolling…";
            try {
                const url = `${API_BASE}/api/voice/wake-word/enroll?phrase=${encodeURIComponent(phrase)}&sensitivity=${encodeURIComponent(sensitivity)}`;
                const res = await fetch(url, { method: "POST", body: fd });
                const data = await res.json();
                if (!res.ok) {
                    showToast(data.detail || "Wake-word enrollment failed", "error");
                } else {
                    _renderWakeWordStatus(data);
                    showToast(`Wake word "${phrase}" enrolled!`, "success");
                }
            } finally {
                enrollBtn.disabled = false;
                enrollBtn.textContent = "Enroll & Save Wake Word";
            }
        });
    }

    const testWwBtn = document.getElementById("testWakeWordBtn");
    if (testWwBtn) {
        testWwBtn.addEventListener("click", async () => {
            if (!window.AegisVoice?.recordWavSample) return;
            const statusEl = document.getElementById("wwStatusText");
            const meter = document.getElementById("wwMeterFill");
            testWwBtn.disabled = true;
            testWwBtn.textContent = "🔴 Say wake word…";
            try {
                const blob = await window.AegisVoice.recordWavSample(2200, (lvl) => {
                    if (meter) meter.style.width = `${Math.round(lvl * 100)}%`;
                });
                const fd = new FormData();
                fd.append("sample", blob, "test.wav");
                const res = await fetch(`${API_BASE}/api/voice/wake-word/test`, { method: "POST", body: fd });
                const d = await res.json();
                const aPct = Math.round((d.acoustic_score || 0) * 100);
                const pPct = Math.round((d.phonetic_score || 0) * 100);
                if (statusEl) {
                    statusEl.textContent = d.detected
                        ? `✅ MATCHED "${d.phrase}"! Acoustic: ${aPct}%, Phonetic: ${pPct}% (heard: "${d.transcript || ""}")`
                        : `❌ Not matched. Acoustic: ${aPct}%, Phonetic: ${pPct}% (heard: "${d.transcript || ""}")`;
                }
            } finally {
                testWwBtn.disabled = false;
                testWwBtn.textContent = "🎧 Test Wake Word";
                if (meter) meter.style.width = "0%";
            }
        });
    }

    const clearWwBtn = document.getElementById("clearWakeWordBtn");
    if (clearWwBtn) {
        clearWwBtn.addEventListener("click", async () => {
            const res = await fetch(`${API_BASE}/api/voice/wake-word`, { method: "DELETE" });
            if (res.ok) {
                _renderWakeWordStatus(await res.json());
                for (let i = 0; i < 4; i++) {
                    _wakeRecordedSamples[i] = null;
                    const b = document.getElementById(`wwRecBtn${i}`);
                    if (b) b.textContent = `🎙 Sample ${i + 1}`;
                }
                showToast("Wake word profile cleared", "info");
            }
        });
    }

    if ('speechSynthesis' in window) {
        window.speechSynthesis.onvoiceschanged = () => {
            window.speechSynthesis.getVoices();
        };
    }
});
