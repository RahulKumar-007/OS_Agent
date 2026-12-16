/**
 * AEGIS Companion Window Controller
 * Orchestrates 4 UI states (orb / pill / drawer / alert), /ws multi-window sync,
 * alert cards, action dispatch, and shared Electron state.
 * Submodules in /assets/js/companion/: ui-state.js, voice.js, drawer.js
 */
(function initCompanionApp() {
  const API_BASE = window.location.origin;

  // DOM references
  const dom = {
    body: document.body,
    orbButton: document.getElementById("orbButton"),
    orbBadge: document.getElementById("orbBadge"),
    orbLevelRing: document.getElementById("orbLevelRing"),
    pillOrbBtn: document.getElementById("pillOrbBtn"),
    pillLevelRing: document.getElementById("pillLevelRing"),
    pillCenter: document.getElementById("pillCenter"),
    pillView: document.getElementById("pillView"),
    pillStatusLabel: document.getElementById("pillStatusLabel"),
    pillWakeTag: document.getElementById("pillWakeTag"),
    pillSubtext: document.getElementById("pillSubtext"),
    pillMicBtn: document.getElementById("pillMicBtn"),
    pillMuteBtn: document.getElementById("pillMuteBtn"),
    pillThreadBtn: document.getElementById("pillThreadBtn"),
    pillMinBtn: document.getElementById("pillMinBtn"),
    pillRestoreBtn: document.getElementById("pillRestoreBtn"),
    pillExecControls: document.getElementById("pillExecControls"),
    pillPauseBtn: document.getElementById("pillPauseBtn"),
    pillStopBtn: document.getElementById("pillStopBtn"),
    pillTakeoverBtn: document.getElementById("pillTakeoverBtn"),
    drawerExecBar: document.getElementById("drawerExecBar"),
    drawerPauseBtn: document.getElementById("drawerPauseBtn"),
    drawerStopBtn: document.getElementById("drawerStopBtn"),
    drawerTakeoverBtn: document.getElementById("drawerTakeoverBtn"),
    drawerView: document.getElementById("drawerView"),
    drawerDragHandle: document.getElementById("drawerDragHandle"),
    drawerWsDot: document.getElementById("drawerWsDot"),
    drawerConvTag: document.getElementById("drawerConvTag"),
    drawerMessages: document.getElementById("drawerMessages"),
    drawerForm: document.getElementById("drawerForm"),
    drawerInput: document.getElementById("drawerInput"),
    drawerExecMode: document.getElementById("drawerExecMode"),
    drawerPermMode: document.getElementById("drawerPermMode"),
    drawerMicBtn: document.getElementById("drawerMicBtn"),
    drawerNewBtn: document.getElementById("drawerNewBtn"),
    drawerRestoreBtn: document.getElementById("drawerRestoreBtn"),
    drawerCloseBtn: document.getElementById("drawerCloseBtn"),
    alertView: document.getElementById("alertView"),
    alertBadge: document.getElementById("alertBadge"),
    alertTitle: document.getElementById("alertTitle"),
    alertBody: document.getElementById("alertBody"),
    alertHint: document.getElementById("alertHint"),
    alertActions: document.getElementById("alertActions"),
    alertDismissBtn: document.getElementById("alertDismissBtn"),
  };

  // Shared mutable state passed to submodules
  const state = {
    uiState: "pill", // orb | pill | drawer | alert
    aiVisualState: "idle", // idle | wake_armed | listening | thinking | executing | speaking | alert
    config: {
      activation_mode: "wake_word",
      voice_profile: "jarvis",
      speech_speed: 0.98,
      dsp_preset: "jarvis_studio",
      whisper_model: "tiny.en",
      voice_muted: false,
      dnd: false,
      auto_open_on_approval: true,
      auto_speak_completion: true,
      follow_up_window_sec: 12,
      approval_window_sec: 15,
      chimes_enabled: true,
    },
    wakeWordEnrolled: false,
    wakePhrase: "",
    isExecRunning: false,
    isExecPaused: false,
    messages: [], // { kind: 'user'|'agent'|'plan'|'report', text, plan, report, taskId }
    pendingAlert: null, // { kind: 'permission'|'done', taskId, plan, spokenPrompt, summary, reversibleSteps }
    unreadCount: 0,
    followUpTimer: null,
  };

  let conversationId = null;
  let executionMode = "auto";
  let permissionMode = "ask_each";
  let activeTaskId = null;
  let takeoverNotified = false;
  let streamingMsgIdx = -1;

  let chatWs = null;
  let reconnectTimer = null;
  let reconnectDelay = 1000;
  let alertAutoDismissTimer = null;
  let alertCountdownTimer = null;

  const tts = new window.AegisVoice.NeuralVoicePlayer();
  const audioStream = new window.AegisVoice.CompanionAudioStreamer();

  // Instantiate submodules
  const actions = {
    sendMessage: (...args) => sendMessage(...args),
    approveTask: (...args) => approveTask(...args),
    rejectTask: (...args) => rejectTask(...args),
    undoTask: (...args) => undoTask(...args),
  };

  const drawer = window.AegisCompanion.createDrawerController({ dom, state, actions });
  const ui = window.AegisCompanion.createUiController({
    dom,
    state,
    callbacks: { scrollDrawerToBottom: drawer.scrollDrawerToBottom },
  });
  const voice = window.AegisCompanion.createVoiceController({
    API_BASE,
    dom,
    state,
    tts,
    audioStream,
    ui,
    actions,
  });

  ui.bindDragAndContext();
  voice.bindAudioCallbacks();

  // ── WebSocket Sync with Backend EventHub (/ws) ────────────────
  async function connectChatWs() {
    if (chatWs && (chatWs.readyState === WebSocket.OPEN || chatWs.readyState === WebSocket.CONNECTING)) {
      return;
    }
    try {
      const wsUrl = await window.aegisWsUrl("/ws?client=companion");
      const sock = new WebSocket(wsUrl);
      chatWs = sock;

      sock.onopen = () => {
        reconnectDelay = 1000;
        dom.drawerWsDot.classList.add("connected");
      };

      sock.onmessage = (ev) => {
        let msg;
        try { msg = JSON.parse(ev.data); } catch { return; }
        handleServerEvent(msg);
      };

      sock.onclose = () => {
        dom.drawerWsDot.classList.remove("connected");
        chatWs = null;
        clearTimeout(reconnectTimer);
        const d = reconnectDelay;
        reconnectDelay = Math.min(reconnectDelay * 2, 20000);
        reconnectTimer = setTimeout(connectChatWs, d);
      };
    } catch {}
  }

  function handleServerEvent(msg) {
    const t = msg.type;
    if (t === "initial_sync") {
      if (msg.conversation_id) {
        conversationId = msg.conversation_id;
        dom.drawerConvTag.textContent = conversationId.slice(0, 8);
      }
      if (Array.isArray(msg.turns) && msg.turns.length && state.messages.length === 0) {
        state.messages = msg.turns.map((turn) => ({
          kind: turn.role === "user" ? "user" : "agent",
          text: turn.content,
        }));
        drawer.renderMessages();
      }
      const awaiting = (msg.pending_tasks || []).find((pt) => pt.status === "awaiting_approval");
      if (awaiting && awaiting.plan) {
        triggerPermissionAlert(awaiting.id, awaiting.plan, awaiting.plan.summary, false);
      }
      const executing = (msg.pending_tasks || []).find((pt) => pt.status === "executing");
      if (executing) {
        activeTaskId = executing.id;
        ui.setExecControlState(true, false);
        ui.setVisualStatus("executing", "Executing plan…");
      }
    } else if (t === "user_message") {
      conversationId = msg.conversation_id || conversationId;
      dom.drawerConvTag.textContent = conversationId ? conversationId.slice(0, 8) : "Live";
      state.messages.push({ kind: "user", text: msg.message || "" });
      drawer.renderMessages();
    } else if (t === "status") {
      ui.setVisualStatus("thinking", msg.message || "Reasoning…");
    } else if (t === "chat_token") {
      ui.setVisualStatus("thinking", "Responding…");
      if (streamingMsgIdx < 0 || !state.messages[streamingMsgIdx]) {
        state.messages.push({ kind: "agent", text: msg.content || "", streaming: true });
        streamingMsgIdx = state.messages.length - 1;
      } else {
        state.messages[streamingMsgIdx].text += msg.content || "";
        state.messages[streamingMsgIdx].streaming = true;
      }
      drawer.renderMessages();
    } else if (t === "chat_complete") {
      activeTaskId = null;
      ui.setExecControlState(false, false);
      window.aegisDesktop?.setGuiControlActive?.(false);
      conversationId = msg.conversation_id || conversationId;
      if (streamingMsgIdx >= 0 && state.messages[streamingMsgIdx]) {
        state.messages[streamingMsgIdx].text = msg.reply || state.messages[streamingMsgIdx].text;
        state.messages[streamingMsgIdx].streaming = false;
      } else {
        state.messages.push({ kind: "agent", text: msg.reply || "", streaming: false });
      }
      streamingMsgIdx = -1;
      drawer.renderMessages();
      if (state.uiState === "orb") {
        state.unreadCount += 1;
        ui.renderBadge();
      }
      const spoken = msg.spoken_summary || msg.reply || "";
      voice.speakText(spoken, { followUpSec: state.config.follow_up_window_sec || 12 });
    } else if (t === "plan") {
      conversationId = msg.conversation_id || conversationId;
      activeTaskId = msg.task_id;
      state.messages.push({ kind: "plan", plan: msg.plan, taskId: msg.task_id });
      drawer.renderMessages();
    } else if (t === "permission_required") {
      triggerPermissionAlert(msg.task_id, msg.plan, msg.spoken_prompt, true);
    } else if (t === "task_executing") {
      if (state.pendingAlert?.taskId === msg.task_id) dismissAlert();
      activeTaskId = msg.task_id || activeTaskId;
      ui.setExecControlState(true, false);
      if (msg.is_gui) {
        window.aegisDesktop?.setGuiControlActive?.(true);
      }
      ui.setVisualStatus("executing", "Executing approved plan…");
    } else if (t === "overlay_status") {
      if (msg.active) {
        activeTaskId = msg.task_id || activeTaskId;
        ui.setExecControlState(true, msg.status === "paused");
        window.aegisDesktop?.setGuiControlActive?.(true);
      }
    } else if (t === "paused") {
      ui.setExecControlState(true, true);
      ui.setVisualStatus("alert", "Paused — Resume, Stop, or Take Over");
    } else if (t === "resumed") {
      ui.setExecControlState(true, false);
      ui.setVisualStatus("executing", "Resumed execution…");
    } else if (t === "redirected") {
      ui.setExecControlState(true, false);
      ui.setVisualStatus("executing", `Redirecting: ${msg.message || ""}`);
      if (msg.origin !== "companion" && msg.message) {
        state.messages.push({ kind: "user", text: `↪ ${msg.message}` });
        drawer.renderMessages();
      }
    } else if (t === "user_takeover") {
      activeTaskId = null;
      takeoverNotified = true;
      ui.setExecControlState(false, false);
      window.aegisDesktop?.setGuiControlActive?.(false);
      state.messages.push({ kind: "agent", text: "✋ User took over desktop control." });
      drawer.renderMessages();
      voice.returnToRestingMicMode();
    } else if (t === "step_complete") {
      const r = msg.result || {};
      ui.setVisualStatus("executing", `Step ${(msg.step_index ?? 0) + 1}: ${r.tool || "running"}`);
    } else if (t === "execution_complete") {
      activeTaskId = null;
      ui.setExecControlState(false, false);
      window.aegisDesktop?.setGuiControlActive?.(false);
      const report = msg.report || {};
      state.messages.push({ kind: "report", report, taskId: msg.task_id });
      drawer.renderMessages();
      const summary = report.synthesis?.summary || msg.spoken_summary || "Task completed.";
      const spoken = msg.spoken_summary || summary;
      triggerCompletionAlert(msg.task_id, "Task Completed", summary, spoken, report.reversible_steps || 0);
    } else if (t === "task_notification") {
      const spoken = msg.spoken_summary || msg.summary;
      triggerCompletionAlert(
        msg.task_id,
        msg.title || "Background Task",
        msg.summary || "",
        spoken,
        msg.reversible_steps || 0,
      );
    } else if (t === "rejected") {
      if (state.pendingAlert?.taskId === msg.task_id) dismissAlert();
      activeTaskId = null;
      if (streamingMsgIdx >= 0 && state.messages[streamingMsgIdx]) state.messages[streamingMsgIdx].streaming = false;
      streamingMsgIdx = -1;
      ui.setExecControlState(false, false);
      window.aegisDesktop?.setGuiControlActive?.(false);
      state.messages.push({ kind: "agent", text: "Plan rejected." });
      drawer.renderMessages();
      voice.returnToRestingMicMode();
    } else if (t === "cancelled") {
      activeTaskId = null;
      if (streamingMsgIdx >= 0 && state.messages[streamingMsgIdx]) state.messages[streamingMsgIdx].streaming = false;
      streamingMsgIdx = -1;
      ui.setExecControlState(false, false);
      window.aegisDesktop?.setGuiControlActive?.(false);
      const skipDup = Boolean(msg.user_takeover && takeoverNotified);
      takeoverNotified = false;
      if (!skipDup) {
        state.messages.push({ kind: "agent", text: msg.user_takeover ? "✋ Agent yielded control." : "Request cancelled." });
        drawer.renderMessages();
      }
      voice.returnToRestingMicMode();
    } else if (t === "error") {
      activeTaskId = null;
      if (streamingMsgIdx >= 0 && state.messages[streamingMsgIdx]) state.messages[streamingMsgIdx].streaming = false;
      streamingMsgIdx = -1;
      ui.setExecControlState(false, false);
      window.aegisDesktop?.setGuiControlActive?.(false);
      state.messages.push({ kind: "agent", text: `Error: ${msg.message || "Request failed"}` });
      drawer.renderMessages();
      voice.speakText(`Error: ${msg.message || "Request failed"}`);
    }
  }

  // ── Alert Cards (Permission & Completion Wake-Ups) ────────────
  function clearAlertTimers() {
    clearTimeout(alertAutoDismissTimer);
    if (alertCountdownTimer) {
      clearInterval(alertCountdownTimer);
      alertCountdownTimer = null;
    }
  }

  function triggerPermissionAlert(taskId, plan, spokenPrompt, shouldSpeak = true) {
    clearAlertTimers();
    state.pendingAlert = { kind: "permission", taskId, plan, spokenPrompt };
    const tier = plan?.max_risk_tier || "read_only";
    const isHigh = Boolean(plan?.has_destructive_steps) || tier === "destructive" || tier === "system_mutation";
    const guiReview = plan?.gui_review || null;

    dom.alertView.className = `alert-view risk-${tier}`;
    dom.alertBadge.textContent = guiReview
      ? (isHigh ? "CONFIRM ACTION" : "GUI REVIEW")
      : (isHigh ? `${tier.replace("_", " ")}` : "PERMISSION");
    dom.alertTitle.textContent = guiReview?.target_label
      ? `Confirm: ${guiReview.target_label}`
      : (plan?.goal || "Approval Required");

    const baseBody = guiReview?.reason || plan?.summary || "Confirm to execute planned steps.";
    dom.alertBody.textContent = guiReview?.active_window_title
      ? `[${guiReview.active_window_title}] ${baseBody}`
      : baseBody;

    const baseHint = isHigh
      ? (tier === "destructive" ? '🎙️ Say "confirm delete" or "cancel"' : '🎙️ Say "confirm execution" or "cancel"')
      : '🎙️ Say "approve", "details", or "cancel"';

    if (guiReview) {
      let remaining = Number(guiReview.countdown_sec || 15);
      const renderCountdown = () => {
        dom.alertHint.textContent = remaining > 0
          ? `⏱ ${remaining}s review · ${baseHint}`
          : `⏸ Awaiting decision · ${baseHint}`;
      };
      renderCountdown();
      alertCountdownTimer = setInterval(() => {
        remaining = Math.max(0, remaining - 1);
        renderCountdown();
        if (remaining <= 0 && alertCountdownTimer) {
          clearInterval(alertCountdownTimer);
          alertCountdownTimer = null;
        }
      }, 1000);
      if (guiReview.target_bounds) {
        window.aegisDesktop?.setGuiControlActive?.(true);
      }
    } else {
      dom.alertHint.textContent = baseHint;
    }

    dom.alertActions.innerHTML = "";
    const approveBtn = document.createElement("button");
    approveBtn.className = isHigh ? "d-btn danger" : "d-btn primary";
    approveBtn.textContent = isHigh ? "Confirm Execute" : "Approve";
    approveBtn.onclick = () => approveTask(taskId);

    const detailsBtn = document.createElement("button");
    detailsBtn.className = "d-btn";
    detailsBtn.textContent = "Details";
    detailsBtn.onclick = () => ui.setUiState("drawer");

    const rejectBtn = document.createElement("button");
    rejectBtn.className = "d-btn";
    rejectBtn.textContent = "Cancel";
    rejectBtn.onclick = () => rejectTask(taskId);

    dom.alertActions.append(approveBtn, detailsBtn, rejectBtn);
    ui.renderBadge();

    if (state.config.auto_open_on_approval !== false) {
      ui.setUiState("alert");
    }
    ui.setVisualStatus("alert", baseBody || "Permission required");
    if (shouldSpeak && spokenPrompt) {
      voice.speakText(spokenPrompt, {
        chime: "alert",
        followUpSec: state.config.approval_window_sec || 15,
      });
    }
  }

  function triggerCompletionAlert(taskId, title, summary, spoken, reversibleSteps) {
    clearAlertTimers();
    state.pendingAlert = { kind: "done", taskId, summary, reversibleSteps };

    dom.alertView.className = "alert-view kind-done";
    dom.alertBadge.textContent = "DONE";
    dom.alertTitle.textContent = title;
    dom.alertBody.textContent = summary;
    dom.alertHint.textContent = reversibleSteps > 0 ? '🎙️ Say "undo that" or ask a follow-up' : "";

    dom.alertActions.innerHTML = "";
    if (reversibleSteps > 0) {
      const undoBtn = document.createElement("button");
      undoBtn.className = "d-btn";
      undoBtn.textContent = "Undo";
      undoBtn.onclick = () => undoTask(taskId);
      dom.alertActions.appendChild(undoBtn);
    }
    const viewBtn = document.createElement("button");
    viewBtn.className = "d-btn primary";
    viewBtn.textContent = "View Thread";
    viewBtn.onclick = () => ui.setUiState("drawer");
    dom.alertActions.appendChild(viewBtn);

    if (state.uiState !== "drawer") {
      ui.setUiState("alert");
      alertAutoDismissTimer = setTimeout(() => {
        if (state.uiState === "alert" && state.pendingAlert?.kind === "done") {
          dismissAlert();
        }
      }, 9000);
    }
    if (state.config.auto_speak_completion !== false && spoken) {
      voice.speakText(spoken, {
        chime: "done",
        followUpSec: state.config.follow_up_window_sec || 12,
      });
    }
  }

  function dismissAlert() {
    clearAlertTimers();
    state.pendingAlert = null;
    ui.renderBadge();
    if (state.uiState === "alert") {
      ui.setUiState("pill");
    }
  }

  dom.alertDismissBtn.onclick = dismissAlert;

  // ── Actions (Chat / Redirect / Approve / Reject / Undo) ───────
  function sendMessage(text) {
    const clean = (text || "").trim();
    if (!clean) return;

    if (state.isExecRunning && activeTaskId && chatWs && chatWs.readyState === WebSocket.OPEN) {
      state.messages.push({ kind: "user", text: `↪ ${clean}` });
      drawer.renderMessages();
      ui.setExecControlState(true, false);
      ui.setVisualStatus("executing", `Redirecting: ${clean}`);
      chatWs.send(JSON.stringify({
        type: "redirect",
        task_id: activeTaskId,
        message: clean,
        conversation_id: conversationId,
        mode: executionMode || "auto",
        permission_mode: permissionMode || "ask_each",
        origin: "companion",
      }));
      return;
    }

    const taskId = crypto?.randomUUID ? crypto.randomUUID() : `t-${Date.now()}`;
    activeTaskId = taskId;
    streamingMsgIdx = -1;
    state.messages.push({ kind: "user", text: clean });
    drawer.renderMessages();
    ui.setVisualStatus("thinking", "Sending directive…");

    if (chatWs && chatWs.readyState === WebSocket.OPEN) {
      chatWs.send(JSON.stringify({
        type: "chat",
        task_id: taskId,
        message: clean,
        conversation_id: conversationId,
        mode: executionMode || "auto",
        permission_mode: permissionMode || "ask_each",
        stream: true,
        origin: "companion",
      }));
    } else {
      fetch(`${API_BASE}/api/chat`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          task_id: taskId,
          message: clean,
          conversation_id: conversationId,
          mode: executionMode || "auto",
          permission_mode: permissionMode || "ask_each",
        }),
      }).then((r) => r.json()).then((data) => {
        if (data.mode === "chat" || (data.mode === "gui" && data.status !== "awaiting_approval")) {
          if (data.status === "cancelled") {
            handleServerEvent({ type: "cancelled", task_id: taskId });
          } else {
            handleServerEvent({ type: "chat_complete", task_id: taskId, conversation_id: data.conversation_id, reply: data.reply });
          }
        } else if (data.plan) {
          handleServerEvent({ type: "plan", task_id: data.task_id, conversation_id: data.conversation_id, plan: data.plan });
          triggerPermissionAlert(data.task_id, data.plan, data.plan.summary, true);
        }
      }).catch(() => {});
    }
  }

  async function approveTask(taskId) {
    dismissAlert();
    ui.setVisualStatus("executing", "Executing plan…");
    if (chatWs && chatWs.readyState === WebSocket.OPEN) {
      chatWs.send(JSON.stringify({ type: "approve", task_id: taskId }));
    } else {
      try {
        const res = await fetch(`${API_BASE}/api/approve`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ task_id: taskId }),
        });
        const data = await res.json().catch(() => ({}));
        if (data.status === "awaiting_approval" && data.plan) {
          handleServerEvent({ type: "plan", task_id: data.task_id || taskId, conversation_id: conversationId, plan: data.plan });
          triggerPermissionAlert(data.task_id || taskId, data.plan, data.plan.summary, true);
        } else if (data.status === "cancelled") {
          handleServerEvent({ type: "cancelled", task_id: data.task_id || taskId });
        } else if (data.report) {
          handleServerEvent({ type: "execution_complete", task_id: data.task_id || taskId, conversation_id: conversationId, report: data.report });
        }
      } catch {}
    }
  }

  async function rejectTask(taskId) {
    dismissAlert();
    if (chatWs && chatWs.readyState === WebSocket.OPEN) {
      chatWs.send(JSON.stringify({ type: "reject", task_id: taskId }));
    } else {
      await fetch(`${API_BASE}/api/reject/${taskId}`, { method: "POST" });
    }
  }

  async function undoTask(taskId) {
    try {
      const res = await fetch(`${API_BASE}/api/tasks/${taskId}/undo`, { method: "POST" });
      const data = await res.json();
      const msg = res.ok ? (data.message || "Actions reverted.") : (data.detail || "Undo failed.");
      state.messages.push({ kind: "agent", text: `↩️ ${msg}` });
      drawer.renderMessages();
      dismissAlert();
      await voice.speakText(msg);
    } catch {}
  }

  // ── UI Button Wiring ──────────────────────────────────────────
  function toggleMicOrBargeIn() {
    if (tts.isSpeaking) {
      voice.openListeningWindow(state.config.follow_up_window_sec || 12, "Interrupted — listening…");
      return;
    }
    if (state.aiVisualState === "listening") {
      audioStream.setMode("idle");
      voice.returnToRestingMicMode();
    } else {
      voice.openListeningWindow(state.config.follow_up_window_sec || 12, "Listening…");
    }
  }

  dom.pillOrbBtn.onclick = toggleMicOrBargeIn;
  dom.pillMicBtn.onclick = toggleMicOrBargeIn;
  dom.drawerMicBtn.onclick = toggleMicOrBargeIn;

  function togglePauseResume() {
    const nextType = state.isExecPaused ? "resume" : "pause";
    if (chatWs && chatWs.readyState === WebSocket.OPEN) {
      chatWs.send(JSON.stringify({ type: nextType, task_id: activeTaskId }));
    }
  }

  async function stopExecution() {
    tts.stop();
    if (chatWs && chatWs.readyState === WebSocket.OPEN) {
      chatWs.send(JSON.stringify({ type: "cancel", task_id: activeTaskId }));
    } else {
      await fetch(`${API_BASE}/api/desktop/abort?reason=cancelled`, { method: "POST" }).catch(() => {});
    }
  }

  async function takeoverExecution() {
    tts.stop();
    if (chatWs && chatWs.readyState === WebSocket.OPEN) {
      chatWs.send(JSON.stringify({ type: "user_takeover", task_id: activeTaskId }));
    } else {
      await fetch(`${API_BASE}/api/desktop/abort?reason=user_takeover`, { method: "POST" }).catch(() => {});
    }
  }

  if (dom.pillPauseBtn) dom.pillPauseBtn.onclick = togglePauseResume;
  if (dom.drawerPauseBtn) dom.drawerPauseBtn.onclick = togglePauseResume;
  if (dom.pillStopBtn) dom.pillStopBtn.onclick = stopExecution;
  if (dom.drawerStopBtn) dom.drawerStopBtn.onclick = stopExecution;
  if (dom.pillTakeoverBtn) dom.pillTakeoverBtn.onclick = takeoverExecution;
  if (dom.drawerTakeoverBtn) dom.drawerTakeoverBtn.onclick = takeoverExecution;

  dom.pillMuteBtn.onclick = () => {
    state.config.voice_muted = !state.config.voice_muted;
    tts.muted = state.config.voice_muted;
    if (state.config.voice_muted) tts.stop();
    dom.pillMuteBtn.textContent = state.config.voice_muted ? "🔇" : "🔊";
    dom.pillMuteBtn.classList.toggle("muted", state.config.voice_muted);
    window.aegisDesktop?.syncSharedState?.({ voiceMuted: state.config.voice_muted });
  };

  dom.pillThreadBtn.onclick = () => ui.setUiState(state.uiState === "drawer" ? "pill" : "drawer");
  dom.drawerCloseBtn.onclick = () => ui.setUiState("pill");
  dom.pillMinBtn.onclick = () => ui.setUiState("orb");
  dom.pillRestoreBtn.onclick = () => window.aegisDesktop?.exitCompanion?.();
  dom.drawerRestoreBtn.onclick = () => window.aegisDesktop?.exitCompanion?.();
  dom.drawerNewBtn.onclick = () => {
    conversationId = null;
    state.messages = [];
    dom.drawerConvTag.textContent = "New";
    drawer.renderMessages();
  };

  dom.drawerForm.onsubmit = (e) => {
    e.preventDefault();
    const val = dom.drawerInput.value.trim();
    if (!val) return;
    dom.drawerInput.value = "";
    sendMessage(val);
  };

  if (dom.drawerExecMode) {
    dom.drawerExecMode.onchange = () => {
      executionMode = dom.drawerExecMode.value || "auto";
      window.aegisDesktop?.syncSharedState?.({ executionMode });
    };
  }
  if (dom.drawerPermMode) {
    dom.drawerPermMode.onchange = () => {
      permissionMode = dom.drawerPermMode.value || "ask_each";
      window.aegisDesktop?.syncSharedState?.({ permissionMode });
    };
  }

  function applySharedStatePatch(st) {
    if (!st || typeof st !== "object") return;
    if (typeof st.voiceMuted === "boolean") {
      state.config.voice_muted = st.voiceMuted;
      tts.muted = st.voiceMuted;
      dom.pillMuteBtn.textContent = st.voiceMuted ? "🔇" : "🔊";
      dom.pillMuteBtn.classList.toggle("muted", st.voiceMuted);
    }
    if (typeof st.dnd === "boolean") {
      state.config.dnd = st.dnd;
    }
    if (typeof st.executionMode === "string" && st.executionMode) {
      executionMode = st.executionMode;
      if (dom.drawerExecMode && dom.drawerExecMode.value !== executionMode) {
        dom.drawerExecMode.value = executionMode;
      }
    }
    if (typeof st.permissionMode === "string" && st.permissionMode) {
      permissionMode = st.permissionMode;
      if (dom.drawerPermMode && dom.drawerPermMode.value !== permissionMode) {
        dom.drawerPermMode.value = permissionMode;
      }
    }
  }

  // ── Electron Shared State & Hotkey Listeners ──────────────────
  window.aegisDesktop?.getSharedState?.().then(applySharedStatePatch).catch(() => {});
  window.aegisDesktop?.onSharedState?.(applySharedStatePatch);

  window.aegisDesktop?.onCompanionEvent?.((evt) => {
    if (!evt) return;
    if (evt.type === "hotkey_ptt") {
      voice.openListeningWindow(state.config.follow_up_window_sec || 12, "Listening…");
    } else if (evt.type === "toggle_orb") {
      ui.setUiState(state.uiState === "orb" ? "pill" : "orb");
    } else if (evt.type === "open_drawer") {
      ui.setUiState("drawer");
    } else if (evt.type === "entered_companion") {
      loadStatusAndWarmup();
    } else if (evt.type === "hotkey_abort") {
      tts.stop();
      ui.setExecControlState(false, false);
      ui.setVisualStatus("idle", "Stopped by user (Ctrl+Shift+X)");
    }
  });

  // ── Bootstrap Status & Warmup ─────────────────────────────────
  async function loadStatusAndWarmup() {
    try {
      const res = await fetch(`${API_BASE}/api/voice/companion/status`);
      if (res.ok) {
        const data = await res.json();
        state.config = { ...state.config, ...(data.config || {}) };
        tts.muted = Boolean(state.config.voice_muted);
        tts.chimesEnabled = state.config.chimes_enabled !== false;
        dom.pillMuteBtn.textContent = state.config.voice_muted ? "🔇" : "🔊";
        dom.pillMuteBtn.classList.toggle("muted", Boolean(state.config.voice_muted));

        const ww = data.wake_word || {};
        state.wakeWordEnrolled = Boolean(ww.enrolled);
        state.wakePhrase = ww.profile?.phrase || "";
        dom.pillWakeTag.textContent = state.wakeWordEnrolled ? `"${state.wakePhrase}"` : "";

        fetch(`${API_BASE}/api/voice/warmup?model=${encodeURIComponent(state.config.whisper_model || "tiny.en")}`, {
          method: "POST",
        }).catch(() => {});

        const keepCurrentVisual = Boolean(
          state.pendingAlert
          || state.isExecRunning
          || ["alert", "executing", "thinking", "speaking"].includes(state.aiVisualState)
        );
        if ((state.config.activation_mode === "wake_word" && state.wakeWordEnrolled) || state.config.activation_mode === "continuous") {
          try {
            await audioStream.start();
            if (!keepCurrentVisual) voice.returnToRestingMicMode();
          } catch {
            if (!keepCurrentVisual) ui.setVisualStatus("idle", "Grant mic permission or tap Mic");
          }
        } else if (!keepCurrentVisual) {
          ui.setVisualStatus("idle", "Tap mic or press Ctrl+Shift+Space");
        }
      }
    } catch {}
  }

  connectChatWs();
  ui.setUiState("pill");
  drawer.renderMessages();
  loadStatusAndWarmup();
})();
