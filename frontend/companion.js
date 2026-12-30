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
    orbProgressArc: document.getElementById("orbProgressArc"),
    orbBgChip: document.getElementById("orbBgChip"),
    pillOrbBtn: document.getElementById("pillOrbBtn"),
    pillLevelRing: document.getElementById("pillLevelRing"),
    pillProgressArc: document.getElementById("pillProgressArc"),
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
    drawerBgBanner: document.getElementById("drawerBgBanner"),
    drawerBgTitle: document.getElementById("drawerBgTitle"),
    drawerBgPct: document.getElementById("drawerBgPct"),
    drawerInspectBgBtn: document.getElementById("drawerInspectBgBtn"),
    drawerDelegateBtn: document.getElementById("drawerDelegateBtn"),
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
      whisper_model: "small",
      voice_muted: false,
      dnd: false,
      auto_open_on_approval: false,
      show_text_alerts: false,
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
    activeBgJob: null,
    delegateNext: false,
    unreadCount: 0,
    followUpTimer: null,
  };

  const MUTE_ICON_ON = '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/><path d="M15.54 8.46a5 5 0 0 1 0 7.07"/><path d="M19.07 4.93a10 10 0 0 1 0 14.14"/></svg>';
  const MUTE_ICON_OFF = '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/><line x1="23" y1="9" x2="17" y2="15"/><line x1="17" y1="9" x2="23" y2="15"/></svg>';
  function renderMuteBtn(muted) {
    if (!dom.pillMuteBtn) return;
    dom.pillMuteBtn.innerHTML = muted ? MUTE_ICON_OFF : MUTE_ICON_ON;
    dom.pillMuteBtn.classList.toggle("muted", Boolean(muted));
  }

  let conversationId = null;
  let executionMode = "auto";
  let permissionMode = "allow_safe";
  let activeTaskId = null;
  let takeoverNotified = false;
  let streamingMsgIdx = -1;
  let ttsStreamStarted = false;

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
    delegateBackground: (...args) => delegateBackground(...args),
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
      const bgJobs = Array.isArray(msg.background_jobs) ? msg.background_jobs : [];
      state.activeBgJob = bgJobs[0] || null;
      ui.updateBackgroundProgress(state.activeBgJob);
    } else if (t === "bg_job_created") {
      state.activeBgJob = msg.job || state.activeBgJob;
      ui.updateBackgroundProgress(state.activeBgJob);
    } else if (t === "bg_job_thinking") {
      if (!state.activeBgJob || state.activeBgJob.id === msg.job_id) {
        state.activeBgJob = {
          ...(state.activeBgJob || { id: msg.job_id, status: "running" }),
          status: msg.status || state.activeBgJob?.status || "running",
          progress_current: msg.progress_current ?? state.activeBgJob?.progress_current ?? 0,
          progress_total: msg.progress_total ?? state.activeBgJob?.progress_total ?? 1,
          current_step: msg.current_step || msg.entry?.message || state.activeBgJob?.current_step || "Working…",
        };
        ui.updateBackgroundProgress(state.activeBgJob);
      }
    } else if (t === "bg_job_progress") {
      if (!state.activeBgJob || state.activeBgJob.id === msg.job_id) {
        state.activeBgJob = {
          ...(state.activeBgJob || { id: msg.job_id }),
          id: msg.job_id,
          status: "running",
          progress_current: msg.progress_current ?? 0,
          progress_total: msg.progress_total ?? 1,
          percent: msg.percent,
          current_step: msg.current_step || "Working…",
        };
        ui.updateBackgroundProgress(state.activeBgJob);
      }
    } else if (t === "bg_job_completed") {
      if (state.activeBgJob?.id === msg.job_id) {
        state.activeBgJob = null;
        ui.updateBackgroundProgress(null);
      }
      state.messages.push({
        kind: "agent",
        text: `Report ready: ${msg.title || "Background Task"}\n${msg.summary || ""}`,
      });
      drawer.renderMessages();
      if (state.uiState === "orb") {
        state.unreadCount += 1;
        ui.renderBadge();
      }
    } else if (t === "bg_job_failed") {
      if (state.activeBgJob?.id === msg.job_id) {
        state.activeBgJob = null;
        ui.updateBackgroundProgress(null);
      }
      state.messages.push({
        kind: "agent",
        text: `Background task failed: ${msg.title || msg.job_id}\n${msg.error || "Unknown error"}`,
      });
      drawer.renderMessages();
      if (state.uiState === "orb") {
        state.unreadCount += 1;
        ui.renderBadge();
      }
      voice.returnToRestingMicMode();
    } else if (t === "bg_job_cancelled") {
      if (state.activeBgJob?.id === msg.job_id) {
        state.activeBgJob = null;
        ui.updateBackgroundProgress(null);
      }
      voice.returnToRestingMicMode();
    } else if (t === "user_message") {
      if (ttsStreamStarted) { ttsStreamStarted = false; tts.stop(); }
      streamingMsgIdx = -1;
      activeTaskId = msg.task_id || activeTaskId;
      conversationId = msg.conversation_id || conversationId;
      dom.drawerConvTag.textContent = conversationId ? conversationId.slice(0, 8) : "Live";
      state.messages.push({ kind: "user", text: msg.message || "" });
      drawer.renderMessages();
    } else if (t === "status") {
      ui.setVisualStatus("thinking", msg.message || "Reasoning…");
    } else if (t === "chat_token") {
      if (activeTaskId && msg.task_id && msg.task_id !== activeTaskId) return;
      ui.setVisualStatus("thinking", "Responding…");
      if (!ttsStreamStarted && !state.config.dnd && !state.config.voice_muted) {
        ttsStreamStarted = tts.startStream({
          apiBase: API_BASE,
          profile: state.config.voice_profile || "jarvis",
          speed: state.config.speech_speed,
          dsp_preset: state.config.dsp_preset,
          onComplete: () => {
            const fu = state.config.follow_up_window_sec || 12;
            if (fu > 0 && state.aiVisualState !== "listening") {
              voice.openListeningWindow(fu, "Listening for follow-up…");
            } else {
              voice.returnToRestingMicMode();
            }
          },
        });
        if (ttsStreamStarted) {
          audioStream.setMode("idle", null, { flush: false });
        }
      }
      if (ttsStreamStarted && msg.content) {
        tts.pushStreamText(msg.content);
      }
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
      if (ttsStreamStarted) {
        ttsStreamStarted = false;
        tts.endStream(spoken);
      } else {
        voice.speakText(spoken, {
          chime: msg.status === "failed" ? "alert" : null,
          followUpSec: state.config.follow_up_window_sec || 12,
        });
      }
    } else if (t === "plan") {
      conversationId = msg.conversation_id || conversationId;
      activeTaskId = msg.task_id;
      state.messages.push({ kind: "plan", plan: msg.plan, taskId: msg.task_id });
      drawer.renderMessages();
      if (msg.auto_approved && msg.task_id && msg.origin === "companion") {
        approveTask(msg.task_id);
      }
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
        msg.source || "task",
        msg.status || "completed",
      );
    } else if (t === "rejected") {
      if (state.pendingAlert?.taskId === msg.task_id) dismissAlert();
      activeTaskId = null;
      if (ttsStreamStarted) { ttsStreamStarted = false; tts.stop(); }
      if (streamingMsgIdx >= 0 && state.messages[streamingMsgIdx]) state.messages[streamingMsgIdx].streaming = false;
      streamingMsgIdx = -1;
      ui.setExecControlState(false, false);
      window.aegisDesktop?.setGuiControlActive?.(false);
      state.messages.push({ kind: "agent", text: "Plan rejected." });
      drawer.renderMessages();
      voice.returnToRestingMicMode();
    } else if (t === "cancelled") {
      activeTaskId = null;
      if (ttsStreamStarted) { ttsStreamStarted = false; tts.stop(); }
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
      if (ttsStreamStarted) { ttsStreamStarted = false; tts.stop(); }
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

  function isVoiceModeActive() {
    return !state.config.voice_muted && !state.config.dnd;
  }

  function shouldShowTextPopup(kind = "permission") {
    // In active voice mode, keep interactions voice-first (orb/pill + TTS + mic).
    // Respect auto_open_on_approval for permission cards and show_text_alerts for completion cards.
    // When muted or in DND, always show the alert card so the user is never silently stuck.
    if (!isVoiceModeActive()) return true;
    if (kind === "permission") return Boolean(state.config.auto_open_on_approval);
    return Boolean(state.config.show_text_alerts);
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

    if (shouldShowTextPopup("permission") && state.uiState !== "drawer") {
      ui.setUiState("alert");
    }
    const voiceHint = isHigh
      ? (tier === "destructive" ? 'Say "confirm delete" or "cancel"' : 'Say "confirm execution" or "cancel"')
      : 'Say "approve" or "cancel"';
    ui.setVisualStatus("alert", isVoiceModeActive() ? voiceHint : (baseBody || "Permission required"));
    if (shouldSpeak) {
      const effectiveSpoken = spokenPrompt || (
        isHigh
          ? `Action requires confirmation: ${baseBody}. Say ${tier === "destructive" ? "confirm delete" : "confirm execution"} or cancel.`
          : `Permission needed: ${baseBody}. Say approve or cancel.`
      );
      voice.speakText(effectiveSpoken, {
        chime: "alert",
        followUpSec: state.config.approval_window_sec || 15,
      });
    }
  }

  function triggerCompletionAlert(taskId, title, summary, spoken, reversibleSteps, source = "task", status = "completed") {
    clearAlertTimers();
    const isFailed = status === "failed";
    state.pendingAlert = { kind: isFailed ? "error" : "done", taskId, summary, reversibleSteps, source };

    dom.alertView.className = isFailed ? "alert-view risk-destructive" : "alert-view kind-done";
    dom.alertBadge.textContent = isFailed
      ? "FAILED"
      : (source === "background" ? "REPORT READY" : "DONE");
    dom.alertTitle.textContent = title;
    dom.alertBody.textContent = summary;
    dom.alertHint.textContent = isFailed
      ? 'Tap Inspect to see the thinking trace'
      : (source === "background"
          ? 'Say "open report" or tap View Report'
          : (reversibleSteps > 0 ? 'Say "undo that" or ask a follow-up' : ""));

    dom.alertActions.innerHTML = "";
    if (!isFailed && reversibleSteps > 0) {
      const undoBtn = document.createElement("button");
      undoBtn.className = "d-btn";
      undoBtn.textContent = "Undo";
      undoBtn.onclick = () => undoTask(taskId);
      dom.alertActions.appendChild(undoBtn);
    }
    const viewBtn = document.createElement("button");
    viewBtn.className = isFailed ? "d-btn danger" : "d-btn primary";
    viewBtn.textContent = (!isFailed && source === "background") ? "View Report" : "Inspect";
    viewBtn.onclick = () => {
      dismissAlert();
      if (source === "background") {
        window.aegisDesktop?.openWorkspaceView?.(isFailed ? "live" : "reports");
      } else {
        ui.setUiState("drawer");
      }
    };
    dom.alertActions.appendChild(viewBtn);

    if (shouldShowTextPopup("done") && state.uiState !== "drawer") {
      ui.setUiState("alert");
    }
    if (isVoiceModeActive() && !isFailed) {
      ui.setVisualStatus("idle", title);
    } else if (isVoiceModeActive() && isFailed) {
      ui.setVisualStatus("alert", summary || title);
    }
    alertAutoDismissTimer = setTimeout(() => {
      if (state.pendingAlert?.taskId === taskId && state.pendingAlert?.kind === "done") {
        dismissAlert();
      }
    }, 11000);
    if (state.config.auto_speak_completion !== false && spoken) {
      voice.speakText(spoken, {
        chime: isFailed ? "alert" : "done",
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

  async function delegateBackground(text, { autoBackground = true } = {}) {
    const clean = (text || "").trim();
    if (!clean) return;
    state.messages.push({ kind: "user", text: clean });
    drawer.renderMessages();
    ui.setVisualStatus("thinking", "Starting background task…");
    try {
      const res = await fetch(`${API_BASE}/api/background/delegate`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ instruction: clean, save_report: true }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        const err = data.detail || "Failed to start background task";
        state.messages.push({ kind: "agent", text: `Error: ${err}` });
        drawer.renderMessages();
        await voice.speakText(`Could not start that task: ${err}`);
        return;
      }
      const job = data.job;
      state.activeBgJob = job;
      ui.updateBackgroundProgress(job);
      state.messages.push({
        kind: "agent",
        text: `Working in the background: ${job.title}. Open Mission Control anytime to inspect my thinking.`,
      });
      drawer.renderMessages();
      await voice.speakText(
        `Got it. I'll handle ${job.title} in the background and alert you when the report is ready.`
      );
      if (autoBackground) {
        await ui.setUiState("orb");
      }
    } catch {
      state.messages.push({ kind: "agent", text: "Error: Backend offline." });
      drawer.renderMessages();
      ui.setVisualStatus("idle", "Backend offline");
    }
  }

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
        permission_mode: permissionMode || "allow_safe",
        origin: "companion",
      }));
      return;
    }

    const taskId = crypto?.randomUUID ? crypto.randomUUID() : `t-${Date.now()}`;
    if (ttsStreamStarted) {
      ttsStreamStarted = false;
      tts.stop();
    }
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
        permission_mode: permissionMode || "allow_safe",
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
          permission_mode: permissionMode || "allow_safe",
        }),
      }).then((r) => r.json()).then((data) => {
        if (data.mode === "chat" || (data.mode === "gui" && data.status !== "awaiting_approval")) {
          if (data.status === "cancelled") {
            handleServerEvent({ type: "cancelled", task_id: taskId });
          } else {
            handleServerEvent({
              type: "chat_complete",
              task_id: taskId,
              conversation_id: data.conversation_id,
              reply: data.reply,
              spoken_summary: data.spoken_summary,
              status: data.status,
            });
          }
        } else if (data.plan) {
          handleServerEvent({
            type: "plan",
            task_id: data.task_id,
            conversation_id: data.conversation_id,
            plan: data.plan,
            auto_approved: Boolean(data.auto_approved),
            origin: "companion",
          });
          if (!data.auto_approved) {
            triggerPermissionAlert(data.task_id, data.plan, data.plan.summary, true);
          }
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

  if (dom.pillMuteBtn) {
    dom.pillMuteBtn.onclick = () => {
      state.config.voice_muted = !state.config.voice_muted;
      tts.muted = state.config.voice_muted;
      if (state.config.voice_muted) tts.stop();
      renderMuteBtn(state.config.voice_muted);
      window.aegisDesktop?.syncSharedState?.({ voiceMuted: state.config.voice_muted });
    };
  }

  if (dom.drawerInspectBgBtn) {
    dom.drawerInspectBgBtn.onclick = () => window.aegisDesktop?.openWorkspaceView?.("live");
  }
  if (dom.drawerDelegateBtn) {
    dom.drawerDelegateBtn.onclick = () => {
      state.delegateNext = !state.delegateNext;
      dom.drawerDelegateBtn.classList.toggle("active", state.delegateNext);
      dom.drawerInput.placeholder = state.delegateNext
        ? "Describe background task to delegate…"
        : "Delegate a task or speak…";
    };
  }

  if (dom.pillThreadBtn) dom.pillThreadBtn.onclick = () => ui.setUiState(state.uiState === "drawer" ? "pill" : "drawer");
  dom.drawerCloseBtn.onclick = () => ui.setUiState("pill");
  dom.pillMinBtn.onclick = () => ui.setUiState("orb");
  dom.pillRestoreBtn.onclick = () => window.aegisDesktop?.openWorkspaceView?.("live");
  dom.drawerRestoreBtn.onclick = () => window.aegisDesktop?.openWorkspaceView?.("live");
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
    if (state.delegateNext) {
      state.delegateNext = false;
      dom.drawerDelegateBtn?.classList.remove("active");
      dom.drawerInput.placeholder = "Delegate a task or speak…";
      delegateBackground(val, { autoBackground: true });
      return;
    }
    sendMessage(val);
  };

  if (dom.drawerExecMode) {
    dom.drawerExecMode.value = executionMode;
    dom.drawerExecMode.onchange = () => {
      executionMode = dom.drawerExecMode.value || "auto";
      window.aegisDesktop?.syncSharedState?.({ executionMode });
    };
  }
  if (dom.drawerPermMode) {
    dom.drawerPermMode.value = permissionMode;
    dom.drawerPermMode.onchange = () => {
      permissionMode = dom.drawerPermMode.value || "allow_safe";
      window.aegisDesktop?.syncSharedState?.({ permissionMode });
    };
  }

  function applySharedStatePatch(st) {
    if (!st || typeof st !== "object") return;
    if (typeof st.voiceMuted === "boolean") {
      state.config.voice_muted = st.voiceMuted;
      tts.muted = st.voiceMuted;
      renderMuteBtn(st.voiceMuted);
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
    } else if (evt.type === "enter_background_orb") {
      ui.setUiState("orb");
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
        renderMuteBtn(Boolean(state.config.voice_muted));

        const ww = data.wake_word || {};
        state.wakeWordEnrolled = Boolean(ww.enrolled);
        state.wakePhrase = ww.profile?.phrase || "";
        dom.pillWakeTag.textContent = state.wakeWordEnrolled ? `"${state.wakePhrase}"` : "";

        fetch(`${API_BASE}/api/voice/warmup?model=${encodeURIComponent(state.config.whisper_model || "small")}`, {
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
  drawer.renderMessages();
  if (window.aegisDesktop?.getSharedState) {
    window.aegisDesktop.getSharedState()
      .then((st) => ui.setUiState(st?.desiredCompanionState === "orb" ? "orb" : "pill"))
      .catch(() => ui.setUiState("pill"));
  } else {
    ui.setUiState("pill");
  }
  loadStatusAndWarmup();
})();
