/**
 * Alpine.js components for the OS Agent frontend.
 * Loaded before app.js; registers via the `alpine:init` event.
 *
 * Migrated slices (framework-first, reactive data + templates):
 *   - startup mode selection (Alpine.data 'startupMode')
 *   - chat / execution-plan flow (Alpine.store 'chat')
 *   - web intelligence hub  (Alpine.data 'webIntel')
 *
 * Shared globals defined in app.js (API_BASE, escapeHtml, showToast,
 * setAiState, speakJarvis, loadSystemStatus, renderStepData, etc.) remain
 * available to these components at runtime.
 */

function fmtTime() {
  return new Date().toLocaleTimeString("en-US", {
    hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false,
  });
}

document.addEventListener("alpine:init", () => {
  // ─────────────────────────────────────────────────────────────
  // Shared app state (mode, chat, voice bridge)
  // ─────────────────────────────────────────────────────────────
  Alpine.store("app", {
    mode: null, // 'hands-free' | 'manual'
    selectMode(mode) {
      this.mode = mode;
      if (mode === "hands-free") {
        jarvisVoiceEnabled = true;
        toggleJarvisVoiceMode(true);
        toggleContinuousHandsFreeVoice();
        showToast("🎙️ Mode 1 Activated: Complete Hands-Free J.A.R.V.I.S.", "info");
      } else {
        jarvisVoiceEnabled = false;
        showToast("💻 Mode 2 Activated: Manual Command Console", "info");
      }
    },
  });

  // ─────────────────────────────────────────────────────────────
  // Chat / execution-plan flow
  // ─────────────────────────────────────────────────────────────
  Alpine.store("chat", {
    messages: [],       // { kind:'user'|'agent'|'plan'|'report', ... }
    thinking: null,     // { done, steps, duration } | null
    executing: false,
    busy: false,

    // Uncontrolled textarea bridging: reads/writes the DOM element so the
    // voice module's direct `.value` writes and form.submit() dispatches
    // keep working untouched.
    inputEl: null,

    send() {
      const el = this.inputEl;
      if (!el) return;
      const message = el.value.trim();
      if (!message || this.busy) return;
      el.value = "";
      this.resizeInput(el);
      this.messages.push({ kind: "user", text: message, ts: fmtTime() });
      this.thinking = { done: false, steps: [], duration: null };
      this.busy = true;
      setAiState("thinking");

      fetch(`${API_BASE}/api/chat`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message }),
      })
        .then(async (res) => {
          if (!res.ok) {
            const err = await res.json().catch(() => ({}));
            this.thinking = null;
            this.busy = false;
            setAiState("idle");
            this.messages.push({
              kind: "agent",
              text: `❌ Error: ${err.detail || "Failed to create plan"}`,
              ts: fmtTime(),
            });
            return;
          }
          const data = await res.json();
          this.thinking = { done: true, steps: data.plan?.steps || [], duration: "0.8" };
          const plan = data.plan;
          const taskId = data.task_id;
          const autoApprove =
            permissionMode === "allow_session" ||
            (permissionMode === "allow_safe" && !plan.has_destructive_steps);
          setTimeout(() => {
            this.thinking = null;
            this.busy = false;
            this.messages.push({ kind: "plan", plan, taskId, ts: fmtTime() });
            if (jarvisVoiceEnabled && plan?.summary) {
              speakJarvis(`Boss, plan generated: ${plan.summary}`);
            } else {
              setAiState("speaking");
              setTimeout(() => setAiState("idle"), 1600);
            }
            if (autoApprove) setTimeout(() => this.approve(taskId), 500);
          }, 600);
        })
        .catch(() => {
          this.thinking = null;
          this.busy = false;
          setAiState("idle");
          this.messages.push({
            kind: "agent",
            text: `❌ Cannot connect to backend at ${API_BASE}. Make sure the server is running.`,
            ts: fmtTime(),
          });
        });
    },

    async approve(taskId) {
      this.executing = true;
      setAiState("executing");
      try {
        const res = await fetch(`${API_BASE}/api/approve`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ task_id: taskId }),
        });
        this.executing = false;
        if (!res.ok) {
          const err = await res.json().catch(() => ({}));
          this.messages.push({
            kind: "agent",
            text: `❌ Execution failed: ${err.detail || "Unknown error"}`,
            ts: fmtTime(),
          });
          setAiState("idle");
          return;
        }
        const data = await res.json();
        this.messages.push({ kind: "report", report: data.report, rawOpen: false, ts: fmtTime() });
        setAiState("speaking");
        setTimeout(() => setAiState("idle"), 1600);
        loadSystemStatus();
      } catch (err) {
        this.executing = false;
        setAiState("idle");
        this.messages.push({ kind: "agent", text: `❌ Execution error: ${err.message}`, ts: fmtTime() });
      }
    },

    async reject(taskId) {
      try {
        await fetch(`${API_BASE}/api/reject/${taskId}`, { method: "POST" });
        this.messages.push({
          kind: "agent",
          text: "❌ Plan rejected. Let me know if you want to try something different.",
          ts: fmtTime(),
        });
      } catch {
        this.messages.push({ kind: "agent", text: "❌ Failed to reject plan.", ts: fmtTime() });
      }
    },

    // Fill the input without submitting (suggestion chips).
    suggest(text) {
      if (!this.inputEl) return;
      this.inputEl.value = text;
      this.inputEl.focus();
      this.resizeInput(this.inputEl);
    },

    resizeInput(el) {
      el.style.height = "auto";
      el.style.height = Math.min(el.scrollHeight, 120) + "px";
    },

    chatKey(e) {
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        this.send();
      }
    },

    // History → chat page (viewTask bridge).
    showTask(task) {
      this.messages = [];
      this.messages.push({ kind: "user", text: task.user_input, ts: fmtTime() });
      if (task.plan_json) {
        this.messages.push({ kind: "plan", plan: task.plan_json, taskId: task.id, ts: fmtTime() });
      }
      if (task.result_json) {
        this.messages.push({ kind: "report", report: task.result_json, rawOpen: false, ts: fmtTime() });
      } else {
        this.messages.push({ kind: "agent", text: "❌ Failed to load task details.", ts: fmtTime() });
      }
    },
  });

  // ─────────────────────────────────────────────────────────────
  // Startup mode selection overlay
  // ─────────────────────────────────────────────────────────────
  Alpine.data("startupMode", () => ({
    visible: true,
    selectMode(mode) {
      this.visible = false;
      Alpine.store("app").selectMode(mode);
    },
  }));

  // ─────────────────────────────────────────────────────────────
  // Web Intelligence Hub
  // ─────────────────────────────────────────────────────────────
  Alpine.data("webIntel", () => ({
    activeTab: "search",
    searchQuery: "",
    searchResults: [],
    searchMeta: "",
    searchLoading: false,
    synthQuery: "",
    synthState: "idle", // idle | loading | done | error
    synthError: "",
    synthData: null,
    scrapeUrl: "",
    scrapeData: null,
    scrapeError: "",
    scrapeLoading: false,

    setTab(tab) {
      this.activeTab = tab;
    },

    // ── helpers (self-contained; escapeHtml global from app.js) ──
    favicon(url) {
      try {
        const domain = new URL(url).hostname;
        return `<img class="result-favicon" src="https://www.google.com/s2/favicons?domain=${encodeURIComponent(domain)}&sz=64" alt="" onerror="this.remove()">`;
      } catch {
        return `<div class="result-favicon">🌐</div>`;
      }
    },

    highlight(text, terms) {
      let out = escapeHtml(text);
      const words = (terms || "").split(/\s+/).filter((w) => w.length > 2).slice(0, 6);
      for (const w of words) {
        const re = new RegExp(`(${w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")})`, "ig");
        out = out.replace(re, "<mark class='hl'>$1</mark>");
      }
      return out;
    },

    mdLite(text) {
      return escapeHtml(text || "")
        .split(/\n/)
        .map((line) => {
          if (/^###\s/.test(line)) return `<h3>${line.slice(4)}</h3>`;
          if (/^##\s/.test(line)) return `<h2>${line.slice(3)}</h2>`;
          if (/^#\s/.test(line)) return `<h1>${line.slice(2)}</h1>`;
          if (/^[-*]\s/.test(line)) return `<li>${line.slice(2)}</li>`;
          if (/^```/.test(line)) return `<code class="synth-code">${line.replace(/^```/, "")}</code>`;
          if (line === "") return "<br>";
          return `<p>${line}</p>`;
        })
        .join("")
        .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
        .replace(/`(.+?)`/g, "<code>$1</code>")
        .replace(/\[(\d+)\]/g, '<span class="cite">[$1]</span>');
    },

    // ── search ──
    async runSearch() {
      const query = this.searchQuery.trim();
      if (!query || this.searchLoading) return;
      this.searchLoading = true;
      this.searchResults = [];
      try {
        const res = await fetch(`${API_BASE}/api/web/search`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ query, max_results: 8 }),
        });
        const data = await res.json();
        if (!res.ok) {
          this.searchMeta = `⚠️ ${data.detail || "Search failed"}`;
        } else if (!data.results?.length) {
          this.searchMeta = `No results found for "${query}"`;
        } else {
          this.searchResults = data.results;
          const n = data.count ?? data.results.length;
          this.searchMeta = `Found ${n} result${n !== 1 ? "s" : ""} for "${query}"${data.cached ? " ⚡ cached" : ""}`;
        }
      } catch {
        this.searchMeta = "⚠️ Network error — is the backend running?";
      } finally {
        this.searchLoading = false;
      }
    },

    // ── synthesis ──
    async runSynth() {
      const query = this.synthQuery.trim();
      if (!query || this.synthState === "loading") return;
      this.synthState = "loading";
      this.synthError = "";
      this.synthData = null;
      try {
        const res = await fetch(`${API_BASE}/api/web/synthesize`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ query, max_results: 4 }),
        });
        const data = await res.json();
        if (!res.ok) {
          this.synthState = "error";
          this.synthError = data.detail || "Synthesis failed";
          return;
        }
        if (!data.sources?.length) {
          this.synthState = "error";
          this.synthError = `No sources found for "${query}"`;
          return;
        }
        this.synthData = data;
        this.synthState = "done";
      } catch {
        this.synthState = "error";
        this.synthError = "⚠️ Network error — is the backend running?";
      }
    },

    // ── scrape / reader view ──
    async runScrape(url) {
      const target = url || this.scrapeUrl.trim();
      if (!target || this.scrapeLoading) return;
      if (url) this.scrapeUrl = target;
      this.scrapeLoading = true;
      this.scrapeError = "";
      this.scrapeData = null;
      try {
        const res = await fetch(`${API_BASE}/api/web/scrape`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ url: target, max_length: 8000 }),
        });
        const data = await res.json();
        if (!res.ok) {
          this.scrapeError = `⚠️ ${data.detail || "Fetch failed"}`;
          return;
        }
        this.scrapeData = data;
      } catch {
        this.scrapeError = "⚠️ Cannot reach backend";
      } finally {
        this.scrapeLoading = false;
      }
    },

    scrapeResult(url) {
      this.setTab("scrape");
      this.runScrape(url);
    },

    // ── save / copy actions ──
    async saveToKb(entry) {
      const content = [
        entry.url ? `Source: ${entry.url}` : "",
        entry.snippet || "",
        entry.text || "",
      ].filter(Boolean).join("\n\n");
      const domain = entry.url ? (() => { try { return new URL(entry.url).hostname; } catch { return ""; } })() : (entry.domain || "");
      const tags = ["web-import", ...(domain ? [domain.split(".").slice(-2)[0]] : [])];
      try {
        const res = await fetch(`${API_BASE}/api/web/save-to-kb`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            title: entry.title || "Web Import",
            content,
            url: entry.url || "",
            tags,
          }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || "Save failed");
        showToast(`📚 Saved to Knowledge Base: ${data.note?.slug || entry.title}`);
      } catch (e) {
        showToast(`Failed to save: ${e.message}`, "error");
      }
    },

    saveSynthToKb() {
      if (!this.synthData) return;
      const citations = this.synthData.sources.map((s, i) => `[${i + 1}] ${s.title} — ${s.url}`).join("\n");
      this.saveToKb({
        title: this.synthData.query,
        snippet: this.synthData.synthesis,
        text: `\n\n--- Sources ---\n${citations}`,
        url: this.synthData.sources[0]?.url || "",
        domain: this.synthData.sources[0]?.domain || "",
      });
    },

    saveScrapeToKb() {
      if (!this.scrapeData) return;
      this.saveToKb({
        title: this.scrapeData.title || this.scrapeUrl,
        url: this.scrapeData.url,
        text: (this.scrapeData.text || "").slice(0, 4000),
      });
    },

    copyCitation(entry) {
      const text = `"${entry.title}" — ${entry.url}`;
      navigator.clipboard?.writeText(text).then(
        () => showToast("📋 Citation copied to clipboard"),
        () => showToast("Copy failed", "error")
      );
    },
  }));
});
