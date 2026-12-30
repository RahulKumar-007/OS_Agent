/**
 * Alpine.js components for the OS Agent frontend.
 * Loaded before app.js; registers via the `alpine:init` event.
 *
 * Migrated slices (framework-first, reactive data + templates):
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

// ─────────────────────────────────────────────────────────────
// Session Bearer Token Bootstrap (Electron IPC / URL hash / sessionStorage)
// ─────────────────────────────────────────────────────────────
(function bootstrapAegisAuth() {
  if (window.__aegisAuthReady) return;
  let token = "";
  let tokenPromptShown = false;

  // Check URL hash (#token=...) or query (?token=...) and strip from address bar
  try {
    const hashMatch = window.location.hash.match(/token=([^&]+)/);
    const urlParams = new URLSearchParams(window.location.search);
    const urlToken = hashMatch ? decodeURIComponent(hashMatch[1]) : (urlParams.get("token") || "");
    if (urlToken) {
      token = urlToken.trim();
      sessionStorage.setItem("aegis_token", token);
      urlParams.delete("token");
      const cleanSearch = urlParams.toString();
      const cleanUrl = window.location.pathname + (cleanSearch ? `?${cleanSearch}` : "");
      window.history.replaceState(null, "", cleanUrl);
    } else {
      token = sessionStorage.getItem("aegis_token") || "";
    }
  } catch {
    // ignore
  }

  window.__aegisToken = token;
  window.__aegisAuthReady = (async () => {
    if (!window.__aegisToken && window.aegisDesktop?.getAuthToken) {
      try {
        const ipcTok = await window.aegisDesktop.getAuthToken();
        if (ipcTok) {
          window.__aegisToken = String(ipcTok).trim();
          sessionStorage.setItem("aegis_token", window.__aegisToken);
        }
      } catch {
        // ignore
      }
    }
    return window.__aegisToken;
  })();

  window.aegisWsUrl = async function (path) {
    await window.__aegisAuthReady;
    const base = new URL(typeof API_BASE !== "undefined" ? API_BASE : window.location.origin);
    const wsProto = base.protocol === "https:" ? "wss:" : "ws:";
    if (!window.__aegisToken) return `${wsProto}//${base.host}${path}`;
    const sep = path.includes("?") ? "&" : "?";
    return `${wsProto}//${base.host}${path}${sep}token=${encodeURIComponent(window.__aegisToken)}`;
  };

  window.aegisAuthUrl = function (url) {
    if (!window.__aegisToken) return url;
    const sep = url.includes("?") ? "&" : "?";
    return `${url}${sep}token=${encodeURIComponent(window.__aegisToken)}`;
  };

  const origFetch = window.fetch.bind(window);
  window.fetch = async function (input, init = {}) {
    const urlStr = typeof input === "string" ? input : (input?.url || "");
    const isApiCall = urlStr.includes("/api/");
    if (isApiCall) {
      await window.__aegisAuthReady;
      if (window.__aegisToken) {
        const headers = new Headers(init.headers || (typeof input !== "string" && input?.headers) || {});
        if (!headers.has("Authorization")) {
          headers.set("Authorization", `Bearer ${window.__aegisToken}`);
        }
        init = { ...init, headers };
      }
    }
    const res = await origFetch(input, init);
    if (isApiCall && res.status === 401 && !tokenPromptShown && !window.aegisDesktop?.isNative) {
      tokenPromptShown = true;
      const entered = window.prompt("NetRunner API authentication is enabled. Paste the session token from your backend terminal:");
      if (entered && entered.trim()) {
        window.__aegisToken = entered.trim();
        sessionStorage.setItem("aegis_token", window.__aegisToken);
        tokenPromptShown = false;
        const headers = new Headers(init.headers || {});
        headers.set("Authorization", `Bearer ${window.__aegisToken}`);
        return origFetch(input, { ...init, headers });
      }
    }
    return res;
  };
})();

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
  // Chat / execution-plan flow (WebSocket streaming + HTTP fallback)
  // ─────────────────────────────────────────────────────────────
  Alpine.store("chat", {
    messages: [],       // { kind:'user'|'agent'|'plan'|'report', ... }
    thinking: null,     // { done, steps, duration, streamPreview, statusText, tokenCount } | null
    executing: false,
    liveSteps: [],
    busy: false,
    conversationId: null,
    activeTaskId: null,
    executionMode: "auto", // "auto" | "plan" | "react" | "gui"
    promptHistory: [],
    promptHistIdx: -1,
    _streamingMsgIdx: -1,
    _ws: null,
    _wsRetryDelay: 1000,
    _wsReconnectTimer: null,
    _thinkStartedAt: 0,

    inputEl: null,

    init() {
      this.connectWs();
      this._initSharedModeSync();
    },

    _initSharedModeSync() {
      const execEl = document.getElementById("executionMode");
      const applyMode = (mode) => {
        if (!mode || typeof mode !== "string") return;
        const store = Alpine.store("chat") || this;
        if (store.executionMode !== mode) {
          store.executionMode = mode;
        }
        if (execEl && execEl.value !== mode) {
          execEl.value = mode;
        }
      };
      if (execEl && !execEl.dataset.syncBound) {
        execEl.dataset.syncBound = "1";
        execEl.addEventListener("change", (e) => {
          const val = e.target.value;
          const store = Alpine.store("chat") || this;
          store.executionMode = val;
          window.aegisDesktop?.syncSharedState?.({ executionMode: val });
        });
      }
      window.aegisDesktop?.getSharedState?.().then((st) => {
        if (st?.executionMode) applyMode(st.executionMode);
      }).catch(() => {});
      window.aegisDesktop?.onSharedState?.((st) => {
        if (st?.executionMode) applyMode(st.executionMode);
      });
    },

    async connectWs() {
      if (this._ws && (this._ws.readyState === WebSocket.OPEN || this._ws.readyState === WebSocket.CONNECTING)) {
        return;
      }
      try {
        const wsUrl = await window.aegisWsUrl("/ws?client=main");
        const sock = new WebSocket(wsUrl);
        this._ws = sock;

        sock.onopen = () => {
          this._wsRetryDelay = 1000;
        };

        sock.onmessage = (event) => {
          let msg;
          try {
            msg = JSON.parse(event.data);
          } catch {
            return;
          }

          if (msg.type === "initial_sync") {
            if (!this.conversationId && msg.conversation_id) {
              this.conversationId = msg.conversation_id;
            }
          } else if (msg.type === "user_message") {
            this.conversationId = msg.conversation_id || this.conversationId;
            this.activeTaskId = msg.task_id || this.activeTaskId;
            this._streamingMsgIdx = -1;
            this.messages.push({ kind: "user", text: msg.message || "", ts: fmtTime() });
            this.thinking = { done: false, steps: [], duration: null, streamPreview: "", statusText: "Processing Companion directive…", tokenCount: 0 };
            this.busy = true;
            setAiState("thinking");
          } else if (msg.type === "task_executing") {
            this.executing = true;
            this.liveSteps = [];
            setAiState("executing");
            if (msg.is_gui) {
              window.aegisDesktop?.setGuiControlActive?.(true);
            }
          } else if (msg.type === "overlay_status") {
            if (msg.active) {
              window.aegisDesktop?.setGuiControlActive?.(true);
            }
          } else if (msg.type === "paused") {
            setAiState("idle");
            showToast("Execution paused", "info");
          } else if (msg.type === "resumed") {
            setAiState("executing");
            showToast("Execution resumed", "info");
          } else if (msg.type === "redirected") {
            setAiState("executing");
            if (msg.origin !== "main" && msg.message) {
              this.messages.push({ kind: "user", text: `↪ ${msg.message}`, ts: fmtTime() });
            }
            if (this.thinking) {
              this.thinking.statusText = `Redirected: ${msg.message || ""}`;
            }
            showToast(`Redirected: ${msg.message || ""}`, "info");
          } else if (msg.type === "user_takeover") {
            this.thinking = null;
            this.executing = false;
            this.busy = false;
            this.activeTaskId = null;
            this._streamingMsgIdx = -1;
            this._takeoverNotified = true;
            window._mainTtsStreaming = false;
            if (typeof _mainNeuralPlayer !== "undefined" && _mainNeuralPlayer) _mainNeuralPlayer.stop();
            setAiState("idle");
            window.aegisDesktop?.setGuiControlActive?.(false);
            this.messages.push({ kind: "agent", text: "✋ User took over control.", ts: fmtTime() });
          } else if (msg.type === "task_notification") {
            showToast(`${msg.title || "Task"}: ${msg.summary || ""}`, msg.status === "failed" ? "error" : "success");
          } else if (msg.type === "status" && this.thinking && !this.thinking.done) {
            this.thinking.statusText = msg.message || "Reasoning…";
          } else if (msg.type === "token" && this.thinking && !this.thinking.done) {
            this.thinking.tokenCount = (this.thinking.tokenCount || 0) + 1;
            this.thinking.statusText = `Drafting execution plan (${this.thinking.tokenCount} chunks)…`;
          } else if (msg.type === "chat_token") {
            this.thinking = null;
            if (jarvisVoiceEnabled && typeof streamJarvisPush === "function") {
              streamJarvisPush(msg.content || "");
            }
            if (this._streamingMsgIdx < 0 || !this.messages[this._streamingMsgIdx]) {
              this.messages.push({ kind: "agent", text: msg.content || "", ts: fmtTime() });
              this._streamingMsgIdx = this.messages.length - 1;
            } else {
              this.messages[this._streamingMsgIdx].text += msg.content || "";
            }
          } else if (msg.type === "chat_complete") {
            this.thinking = null;
            this.executing = false;
            this.busy = false;
            this.activeTaskId = null;
            this.conversationId = msg.conversation_id || this.conversationId;
            if (this._streamingMsgIdx >= 0 && this.messages[this._streamingMsgIdx]) {
              this.messages[this._streamingMsgIdx].text = msg.reply || this.messages[this._streamingMsgIdx].text;
            } else {
              this.messages.push({ kind: "agent", text: msg.reply || "", ts: fmtTime() });
            }
            this._streamingMsgIdx = -1;
            if (jarvisVoiceEnabled) {
              const spoken = msg.spoken_summary || msg.reply || "";
              if (typeof streamJarvisEnd === "function" && window._mainTtsStreaming) {
                streamJarvisEnd(spoken);
              } else if (spoken && typeof speakJarvis === "function") {
                speakJarvis(spoken);
              }
            } else {
              setAiState("idle");
            }
            window.aegisDesktop?.setGuiControlActive?.(false);
            loadSystemStatus();
          } else if (msg.type === "plan") {
            const elapsed = this._thinkStartedAt ? ((Date.now() - this._thinkStartedAt) / 1000).toFixed(1) : "0.8";
            this.executing = false;
            this.liveSteps = [];
            this.conversationId = msg.conversation_id || this.conversationId;
            this.thinking = { done: true, steps: msg.plan?.steps || [], duration: elapsed, streamPreview: "", statusText: "Plan ready" };
            this._finishPlan(msg.plan, msg.task_id, msg.auto_approved, msg.origin);
          } else if (msg.type === "step_complete") {
            this.liveSteps.push(msg.result);
          } else if (msg.type === "execution_complete") {
            this.executing = false;
            this.busy = false;
            this.activeTaskId = null;
            this.liveSteps = [];
            window.aegisDesktop?.setGuiControlActive?.(false);
            this.messages.push({ kind: "report", report: msg.report, rawOpen: false, ts: fmtTime() });
            setAiState("speaking");
            setTimeout(() => setAiState("idle"), 1600);
            loadSystemStatus();
          } else if (msg.type === "cancelled") {
            this.thinking = null;
            this.executing = false;
            this.busy = false;
            this.activeTaskId = null;
            this._streamingMsgIdx = -1;
            window._mainTtsStreaming = false;
            if (typeof _mainNeuralPlayer !== "undefined" && _mainNeuralPlayer) _mainNeuralPlayer.stop();
            setAiState("idle");
            window.aegisDesktop?.setGuiControlActive?.(false);
            const skipDup = Boolean(msg.user_takeover && this._takeoverNotified);
            this._takeoverNotified = false;
            if (!skipDup) {
              this.messages.push({ kind: "agent", text: msg.user_takeover ? "✋ Agent yielded control." : "⏹️ Request cancelled.", ts: fmtTime() });
            }
          } else if (msg.type === "rejected") {
            this.thinking = null;
            this.executing = false;
            this.busy = false;
            this.activeTaskId = null;
            this._streamingMsgIdx = -1;
            window._mainTtsStreaming = false;
            if (typeof _mainNeuralPlayer !== "undefined" && _mainNeuralPlayer) _mainNeuralPlayer.stop();
            setAiState("idle");
            window.aegisDesktop?.setGuiControlActive?.(false);
            this.messages.push({
              kind: "agent",
              text: "❌ Plan rejected. Let me know if you want to try something different.",
              ts: fmtTime(),
            });
          } else if (msg.type === "error") {
            this.thinking = null;
            this.executing = false;
            this.liveSteps = [];
            this.busy = false;
            this.activeTaskId = null;
            this._streamingMsgIdx = -1;
            window._mainTtsStreaming = false;
            if (typeof _mainNeuralPlayer !== "undefined" && _mainNeuralPlayer) _mainNeuralPlayer.stop();
            setAiState("idle");
            window.aegisDesktop?.setGuiControlActive?.(false);
            this.messages.push({
              kind: "agent",
              text: `❌ Error: ${msg.message || "Request failed"}`,
              ts: fmtTime(),
            });
          }
        };

        sock.onclose = () => {
          this._ws = null;
          clearTimeout(this._wsReconnectTimer);
          const delay = this._wsRetryDelay;
          this._wsRetryDelay = Math.min(this._wsRetryDelay * 2, 30000);
          this._wsReconnectTimer = setTimeout(() => this.connectWs(), delay);
        };

        sock.onerror = () => {
          // onclose handles reconnect
        };
      } catch {
        // Fall back to HTTP if WebSocket constructor fails
      }
    },

    _finishPlan(plan, taskId, backendAutoApproved = null, origin = null) {
      const autoApprove =
        backendAutoApproved != null
          ? Boolean(backendAutoApproved)
          : (permissionMode === "allow_session" ||
             (permissionMode === "allow_safe" && !plan.has_destructive_steps && plan.max_risk_tier === "read_only"));
      this.thinking = null;
      this.busy = false;
      this.messages.push({ kind: "plan", plan, taskId, ts: fmtTime() });
      if (autoApprove) {
        if (origin !== "companion") this.approve(taskId);
        return;
      }
      if (jarvisVoiceEnabled && plan?.summary) {
        speakJarvis(`Plan ready: ${plan.summary}`);
      } else {
        setAiState("idle");
      }
    },

    send() {
      const el = this.inputEl;
      if (!el) return;
      const message = el.value.trim();
      if (!message) return;

      // Mid-run typed redirection when a task is actively running over WebSocket
      if (this.busy && this.activeTaskId && this._ws && this._ws.readyState === WebSocket.OPEN) {
        this.promptHistory.push(message);
        this.promptHistIdx = this.promptHistory.length;
        el.value = "";
        this.resizeInput(el);
        this.messages.push({ kind: "user", text: `↪ ${message}`, ts: fmtTime() });
        if (this.thinking) {
          this.thinking.statusText = `Redirecting: ${message}`;
        }
        this._ws.send(JSON.stringify({
          type: "redirect",
          task_id: this.activeTaskId,
          message,
          conversation_id: this.conversationId,
          mode: this.executionMode || "auto",
          permission_mode: permissionMode || "allow_safe",
          origin: "main",
        }));
        return;
      }

      if (this.busy) return;
      this.promptHistory.push(message);
      this.promptHistIdx = this.promptHistory.length;
      el.value = "";
      this.resizeInput(el);
      this.messages.push({ kind: "user", text: message, ts: fmtTime() });
      this._thinkStartedAt = Date.now();
      this._streamingMsgIdx = -1;
      window._mainTtsStreaming = false;
      if (typeof _mainNeuralPlayer !== "undefined" && _mainNeuralPlayer) _mainNeuralPlayer.stop();
      const taskId = (crypto?.randomUUID ? crypto.randomUUID() : `t-${Date.now()}`);
      this.activeTaskId = taskId;
      this.thinking = { done: false, steps: [], duration: null, streamPreview: "", statusText: "Routing intent & selecting tools…", tokenCount: 0 };
      this.busy = true;
      setAiState("thinking");

      if (this._ws && this._ws.readyState === WebSocket.OPEN) {
        this._ws.send(JSON.stringify({
          type: "chat",
          task_id: taskId,
          message,
          conversation_id: this.conversationId,
          mode: this.executionMode || "auto",
          permission_mode: permissionMode || "allow_safe",
          stream: true,
          origin: "main",
        }));
        return;
      }

      fetch(`${API_BASE}/api/chat`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          task_id: taskId,
          message,
          conversation_id: this.conversationId,
          mode: this.executionMode || "auto",
          permission_mode: permissionMode || "allow_safe",
        }),
      })
        .then(async (res) => {
          if (!res.ok) {
            const err = await res.json().catch(() => ({}));
            this.thinking = null;
            this.busy = false;
            this.activeTaskId = null;
            setAiState("idle");
            this.messages.push({
              kind: "agent",
              text: `❌ Error: ${err.detail || "Failed to process request"}`,
              ts: fmtTime(),
            });
            return;
          }
          const data = await res.json();
          const elapsed = ((Date.now() - this._thinkStartedAt) / 1000).toFixed(1);
          this.conversationId = data.conversation_id || this.conversationId;
          if (data.mode === "chat" || (data.mode === "gui" && data.status !== "awaiting_approval")) {
            this.thinking = null;
            this.executing = false;
            this.busy = false;
            this.activeTaskId = null;
            if (data.status === "cancelled") {
              this.messages.push({ kind: "agent", text: "⏹️ Request cancelled.", ts: fmtTime() });
            } else if (data.report && Array.isArray(data.report.steps) && data.report.steps.length > 0) {
              this.messages.push({ kind: "report", report: data.report, rawOpen: false, ts: fmtTime() });
            } else {
              this.messages.push({ kind: "agent", text: data.reply || "", ts: fmtTime() });
            }
            setAiState("idle");
            window.aegisDesktop?.setGuiControlActive?.(false);
            loadSystemStatus();
            return;
          }
          this.thinking = { done: true, steps: data.plan?.steps || [], duration: elapsed, streamPreview: "", statusText: "Plan ready" };
          this._finishPlan(data.plan, data.task_id, data.auto_approved);
        })
        .catch(() => {
          this.thinking = null;
          this.busy = false;
          this.activeTaskId = null;
          setAiState("idle");
          this.messages.push({
            kind: "agent",
            text: `❌ Cannot connect to backend at ${API_BASE}. Make sure the server is running.`,
            ts: fmtTime(),
          });
        });
    },

    async cancel() {
      const tid = this.activeTaskId;
      if (this._ws && this._ws.readyState === WebSocket.OPEN) {
        this._ws.send(JSON.stringify({ type: "cancel", task_id: tid }));
      } else if (tid) {
        await fetch(`${API_BASE}/api/tasks/${tid}/cancel`, { method: "POST" }).catch(() => {});
      }
      this.thinking = null;
      this.executing = false;
      this.busy = false;
      this.activeTaskId = null;
      this._streamingMsgIdx = -1;
      setAiState("idle");
    },

    async approve(taskId) {
      this.executing = true;
      this.liveSteps = [];
      setAiState("executing");

      if (this._ws && this._ws.readyState === WebSocket.OPEN) {
        this._ws.send(JSON.stringify({ type: "approve", task_id: taskId }));
        return;
      }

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
        if (data.status === "awaiting_approval" && data.plan) {
          this.activeTaskId = data.task_id || taskId;
          this._finishPlan(data.plan, data.task_id || taskId, false);
          return;
        }
        if (data.status === "cancelled") {
          this.activeTaskId = null;
          this.messages.push({ kind: "agent", text: "⏹️ Request cancelled.", ts: fmtTime() });
          setAiState("idle");
          return;
        }
        this.activeTaskId = null;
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
      if (this._ws && this._ws.readyState === WebSocket.OPEN) {
        this._ws.send(JSON.stringify({ type: "reject", task_id: taskId }));
        return;
      }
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

    async undo(taskId, msgRef) {
      try {
        const res = await fetch(`${API_BASE}/api/tasks/${taskId}/undo`, { method: "POST" });
        const data = await res.json();
        if (!res.ok) {
          showToast(data.detail || "Undo failed", "error");
          return;
        }
        if (msgRef) {
          msgRef.undone = true;
          msgRef.undoMessage = data.message || `Reverted ${data.reverted} action(s)`;
        }
        showToast(data.message || "Actions reverted", "success");
      } catch (e) {
        showToast(`Undo failed: ${e.message}`, "error");
      }
    },

    // Fill the input without submitting (suggestion chips).
    suggest(text) {
      if (!this.inputEl) return;
      this.inputEl.value = text;
      this.inputEl.focus();
      this.resizeInput(this.inputEl);
    },

    newSession() {
      this.messages = [];
      this.thinking = null;
      this.executing = false;
      this.liveSteps = [];
      this.busy = false;
      this.conversationId = null;
      setAiState("idle");
    },

    resizeInput(el) {
      el.style.height = "auto";
      el.style.height = Math.min(el.scrollHeight, 120) + "px";
    },

    chatKey(e) {
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        this.send();
      } else if (e.key === "Escape" && (this.busy || this.executing)) {
        e.preventDefault();
        this.cancel();
      } else if (e.key === "ArrowUp" && this.inputEl && !this.inputEl.value && this.promptHistory.length > 0) {
        e.preventDefault();
        this.promptHistIdx = Math.max(0, this.promptHistIdx - 1);
        this.inputEl.value = this.promptHistory[this.promptHistIdx] || "";
        this.resizeInput(this.inputEl);
      } else if (e.key === "ArrowDown" && this.inputEl && this.promptHistory.length > 0) {
        if (this.promptHistIdx < this.promptHistory.length - 1) {
          this.promptHistIdx += 1;
          this.inputEl.value = this.promptHistory[this.promptHistIdx] || "";
        } else {
          this.promptHistIdx = this.promptHistory.length;
          this.inputEl.value = "";
        }
        this.resizeInput(this.inputEl);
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
      // Local-first privacy: never send visited domains to third-party favicon services.
      try {
        const domain = new URL(url).hostname;
        const letter = escapeHtml((domain.replace(/^www\./, "")[0] || "W").toUpperCase());
        return `<div class="result-favicon" title="${escapeAttr(domain)}">${letter}</div>`;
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
