/**
 * NetRunner Frontend — Shared Utilities & API Helpers
 * Loaded before alpine-components.js and feature modules.
 */

const API_BASE =
  window.location.protocol.startsWith("http") && window.location.port === "8000"
    ? window.location.origin
    : "http://127.0.0.1:8000";
const API = API_BASE;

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

// ─── Escaping & Encoding Helpers ────────────────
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

function phase2Output(id, data) {
  const el = document.getElementById(id);
  if (!el) return;
  if (typeof data === "object") {
    el.textContent = JSON.stringify(data, null, 2);
  } else {
    el.textContent = String(data);
  }
}

async function apiFetch(path, options = {}) {
  try {
    const res = await fetch(API + path, {
      headers: { "Content-Type": "application/json" },
      ...options,
    });
    const json = await res.json();
    return { ok: res.ok, data: json };
  } catch (e) {
    return { ok: false, data: { detail: String(e) } };
  }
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
