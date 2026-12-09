/**
 * AEGIS Companion Window Controller
 * Handles 4 UI states (orb / pill / drawer / alert), pointer drag + tap,
 * /ws multi-window sync, custom wake-word + Whisper voice commands,
 * neural JARVIS TTS playback with barge-in, and voice-gated approvals.
 */
(function initCompanionApp() {
  const API_BASE = window.location.origin;

  // DOM references
  const body = document.body;
  const orbButton = document.getElementById("orbButton");
  const orbBadge = document.getElementById("orbBadge");
  const orbLevelRing = document.getElementById("orbLevelRing");
  const pillOrbBtn = document.getElementById("pillOrbBtn");
  const pillLevelRing = document.getElementById("pillLevelRing");
  const pillCenter = document.getElementById("pillCenter");
  const pillView = document.getElementById("pillView");
  const pillStatusLabel = document.getElementById("pillStatusLabel");
  const pillWakeTag = document.getElementById("pillWakeTag");
  const pillSubtext = document.getElementById("pillSubtext");
  const pillMicBtn = document.getElementById("pillMicBtn");
  const pillMuteBtn = document.getElementById("pillMuteBtn");
  const pillThreadBtn = document.getElementById("pillThreadBtn");
  const pillMinBtn = document.getElementById("pillMinBtn");
  const pillRestoreBtn = document.getElementById("pillRestoreBtn");

  const drawerView = document.getElementById("drawerView");
  const drawerDragHandle = document.getElementById("drawerDragHandle");
  const drawerWsDot = document.getElementById("drawerWsDot");
  const drawerConvTag = document.getElementById("drawerConvTag");
  const drawerMessages = document.getElementById("drawerMessages");
  const drawerForm = document.getElementById("drawerForm");
  const drawerInput = document.getElementById("drawerInput");
  const drawerMicBtn = document.getElementById("drawerMicBtn");
  const drawerNewBtn = document.getElementById("drawerNewBtn");
  const drawerRestoreBtn = document.getElementById("drawerRestoreBtn");
  const drawerCloseBtn = document.getElementById("drawerCloseBtn");

  const alertView = document.getElementById("alertView");
  const alertBadge = document.getElementById("alertBadge");
  const alertTitle = document.getElementById("alertTitle");
  const alertBody = document.getElementById("alertBody");
  const alertHint = document.getElementById("alertHint");
  const alertActions = document.getElementById("alertActions");
  const alertDismissBtn = document.getElementById("alertDismissBtn");

  // State
  let uiState = "pill"; // orb | pill | drawer | alert
  let aiVisualState = "idle"; // idle | wake_armed | listening | thinking | executing | speaking | alert
  let config = {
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
  };
  let wakeWordEnrolled = false;
  let wakePhrase = "";
  let conversationId = null;
  let activeTaskId = null;
  let messages = []; // { kind: 'user'|'agent'|'plan'|'report', text, plan, report, taskId }
  let streamingMsgIdx = -1;
  let pendingAlert = null; // { kind: 'permission'|'done', taskId, plan, spokenPrompt, summary, reversibleSteps }
  let unreadCount = 0;

  let chatWs = null;
  let reconnectTimer = null;
  let reconnectDelay = 1000;
  let followUpTimer = null;
  let alertAutoDismissTimer = null;

  const tts = new window.AegisVoice.NeuralVoicePlayer();
  const audioStream = new window.AegisVoice.CompanionAudioStreamer();

  // ── Visual State & Bounds Management ──────────────────────────
  async function setUiState(nextState) {
    uiState = nextState;
    body.classList.remove("state-orb", "state-pill", "state-drawer", "state-alert");
    body.classList.add(`state-${nextState}`);

    drawerView.classList.toggle("hidden", nextState !== "drawer");
    alertView.classList.toggle("hidden", nextState !== "alert");
    pillView.classList.toggle("hidden", nextState === "orb");

    if (nextState === "drawer" || nextState === "alert") {
      unreadCount = 0;
      renderBadge();
    }

    if (window.aegisDesktop?.setCompanionState) {
      try {
        const res = await window.aegisDesktop.setCompanionState(nextState);
        if (res?.anchorSide === "top") {
          body.classList.remove("anchor-bottom");
          body.classList.add("anchor-top");
        } else {
          body.classList.remove("anchor-top");
          body.classList.add("anchor-bottom");
        }
      } catch {}
    }

    if (nextState === "drawer") {
      scrollDrawerToBottom();
    }
  }

  function setVisualStatus(state, subtext = null) {
    aiVisualState = state;
    const classes = ["state-idle", "state-wake_armed", "state-listening", "state-thinking", "state-executing", "state-speaking", "state-alert"];
    for (const el of [orbButton, pillOrbBtn]) {
      el.classList.remove(...classes);
      el.classList.add(`state-${state}`);
    }

    const labels = {
      idle: "AEGIS READY",
      wake_armed: wakeWordEnrolled ? `ARMED · "${wakePhrase}"` : "AEGIS READY",
      listening: "LISTENING…",
      thinking: "ANALYZING…",
      executing: "EXECUTING…",
      speaking: "SPEAKING",
      alert: "ATTENTION",
    };
    pillStatusLabel.textContent = labels[state] || "AEGIS READY";

    const micActive = state === "listening";
    pillMicBtn.classList.toggle("active", micActive);
    drawerMicBtn.classList.toggle("active", micActive);

    if (subtext !== null) {
      pillSubtext.textContent = subtext;
    }
  }

  function renderBadge() {
    if (unreadCount > 0 || pendingAlert?.kind === "permission") {
      orbBadge.textContent = pendingAlert?.kind === "permission" ? "!" : String(unreadCount);
      orbBadge.classList.remove("hidden");
    } else {
      orbBadge.classList.add("hidden");
    }
  }

  function updateLevelRings(level) {
    const scale = 1 + Math.min(0.35, level * 0.45);
    const alpha = Math.min(0.85, level * 1.1);
    const color = aiVisualState === "listening"
      ? `rgba(16, 185, 129, ${alpha})`
      : `rgba(34, 211, 238, ${alpha * 0.6})`;
    for (const ring of [orbLevelRing, pillLevelRing]) {
      if (!ring) continue;
      ring.style.transform = `scale(${scale.toFixed(2)})`;
      ring.style.borderColor = color;
    }
  }

  // ── Drag vs Tap Pointer Helper ────────────────────────────────
  function makeDraggable(el, onTap) {
    let dragging = false;
    let moved = false;
    let startScreenX = 0;
    let startScreenY = 0;
    let startWinX = 0;
    let startWinY = 0;

    el.addEventListener("pointerdown", async (e) => {
      if (e.button !== 0) return;
      if (e.target.closest("button") && e.currentTarget !== e.target.closest("button")) {
        // Let inner icon buttons handle their own clicks without dragging
        return;
      }
      dragging = true;
      moved = false;
      startScreenX = e.screenX;
      startScreenY = e.screenY;
      if (window.aegisDesktop?.getCompanionBounds) {
        const b = await window.aegisDesktop.getCompanionBounds();
        if (b) {
          startWinX = b.x;
          startWinY = b.y;
        }
      }
      try { el.setPointerCapture(e.pointerId); } catch {}
    });

    el.addEventListener("pointermove", (e) => {
      if (!dragging) return;
      const dx = e.screenX - startScreenX;
      const dy = e.screenY - startScreenY;
      if (!moved && Math.hypot(dx, dy) > 5) {
        moved = true;
      }
      if (moved && window.aegisDesktop?.moveCompanionTo) {
        window.aegisDesktop.moveCompanionTo(startWinX + dx, startWinY + dy);
      }
    });

    const finish = async (e) => {
      if (!dragging) return;
      dragging = false;
      try { el.releasePointerCapture(e.pointerId); } catch {}
      if (moved) {
        if (window.aegisDesktop?.snapCompanion) {
          await window.aegisDesktop.snapCompanion();
        }
      } else if (onTap) {
        onTap(e);
      }
    };

    el.addEventListener("pointerup", finish);
    el.addEventListener("pointercancel", finish);
  }

  makeDraggable(orbButton, () => {
    if (pendingAlert) setUiState("alert");
    else setUiState("pill");
  });
  makeDraggable(pillView, (e) => {
    if (e.target.closest("#pillCenter")) {
      setUiState(uiState === "drawer" ? "pill" : "drawer");
    }
  });
  makeDraggable(drawerDragHandle, null);

  window.addEventListener("contextmenu", (e) => {
    e.preventDefault();
    window.aegisDesktop?.showCompanionContextMenu?.();
  });

  // ── Audio & Speech Orchestration ──────────────────────────────
  function clearFollowUpTimer() {
    if (followUpTimer) {
      clearTimeout(followUpTimer);
      followUpTimer = null;
    }
  }

  function returnToRestingMicMode() {
    clearFollowUpTimer();
    if (config.activation_mode === "wake_word" && wakeWordEnrolled) {
      audioStream.setMode("wake_armed", config.whisper_model);
      setVisualStatus("wake_armed", `Say "${wakePhrase}" or tap mic…`);
    } else if (config.activation_mode === "continuous") {
      audioStream.setMode("listening_command", config.whisper_model);
      setVisualStatus("listening", "Continuous listening…");
    } else {
      audioStream.setMode("idle", config.whisper_model);
      setVisualStatus("idle", "Tap mic or press Ctrl+Shift+Space");
    }
  }

  function openListeningWindow(seconds = null, promptHint = "Listening…") {
    clearFollowUpTimer();
    tts.stop();
    audioStream.start().then(() => {
      audioStream.setMode("listening_command", config.whisper_model);
      setVisualStatus("listening", promptHint);
      const sec = seconds || config.follow_up_window_sec || 12;
      followUpTimer = setTimeout(() => {
        if (aiVisualState === "listening") {
          returnToRestingMicMode();
        }
      }, sec * 1000);
    }).catch((err) => {
      setVisualStatus("idle", `Mic error: ${err.message || "unavailable"}`);
    });
  }

  async function speakText(text, { chime = null, followUpSec = null } = {}) {
    if (config.dnd || config.voice_muted) {
      return;
    }
    // Echo guard: pause mic stream while assistant speaks
    const prevMode = audioStream.mode;
    audioStream.setMode("idle");
    if (chime) tts.playChime(chime);
    setVisualStatus("speaking", text);

    await tts.speak(text, {
      apiBase: API_BASE,
      profile: config.voice_profile || "jarvis",
      speed: config.speech_speed,
      dsp_preset: config.dsp_preset,
    });

    // 400ms echo tail guard before re-arming mic
    await new Promise((r) => setTimeout(r, 400));

    if (followUpSec && followUpSec > 0) {
      openListeningWindow(followUpSec, pendingAlert?.kind === "permission" ? "Say response…" : "Listening for follow-up…");
    } else if (prevMode === "wake_armed" || (config.activation_mode === "wake_word" && wakeWordEnrolled)) {
      returnToRestingMicMode();
    } else {
      setVisualStatus("idle");
    }
  }

  tts.onStateChange = (speaking) => {
    if (!speaking && aiVisualState === "speaking") {
      setVisualStatus(wakeWordEnrolled && config.activation_mode === "wake_word" ? "wake_armed" : "idle");
    }
  };

  audioStream.onLevel = updateLevelRings;
  audioStream.onMessage = async (msg) => {
    if (msg.type === "wake_detected") {
      clearFollowUpTimer();
      tts.stop();
      tts.playChime("wake");
      setVisualStatus("listening", `Heard "${msg.phrase}" — listening…`);
      followUpTimer = setTimeout(() => {
        if (aiVisualState === "listening") returnToRestingMicMode();
      }, 14000);
    } else if (msg.type === "transcript_final") {
      clearFollowUpTimer();
      const text = (msg.text || "").trim();
      if (!text) {
        returnToRestingMicMode();
        return;
      }
      await handleVoiceTranscript(text);
    } else if (msg.type === "speech_empty") {
      returnToRestingMicMode();
    }
  };

  // ── Voice Intent Handling (Approvals, Undo, Navigation, Chat) ──
  async function handleVoiceTranscript(text) {
    const lower = text.toLowerCase().trim();
    pillSubtext.textContent = `"${text}"`;

    // 1. Check active permission alert first
    if (pendingAlert && pendingAlert.kind === "permission") {
      const plan = pendingAlert.plan || {};
      const tier = plan.max_risk_tier || "read_only";
      const isHighRisk = Boolean(plan.has_destructive_steps) || tier === "destructive" || tier === "system_mutation";

      const isReject = /\b(cancel|reject|abort|stop|no|don't|do not)\b/i.test(lower);
      const isDetails = /\b(details|explain|what files|read|steps)\b/i.test(lower);

      if (isReject) {
        tts.playChime("cancel");
        await rejectTask(pendingAlert.taskId);
        await speakText("Cancelled.");
        return;
      }
      if (isDetails) {
        await setUiState("drawer");
        const stepDesc = (plan.steps || []).map((s, i) => `Step ${i + 1}: ${s.description || s.tool}`).join(". ");
        await speakText(stepDesc || plan.summary || "No additional details.", { followUpSec: config.approval_window_sec || 15 });
        return;
      }

      if (isHighRisk) {
        const strongConfirm = /\b(confirm delete|confirm execution|confirm action|yes confirm|confirm permanently|confirm)\b/i.test(lower);
        const weakApprove = /\b(yes|approve|ok|okay|sure|go ahead|do it)\b/i.test(lower);
        if (strongConfirm) {
          tts.playChime("confirm");
          await approveTask(pendingAlert.taskId);
          return;
        }
        if (weakApprove) {
          const phrase = tier === "destructive" ? "confirm delete" : "confirm execution";
          await speakText(`This is a high-risk action. Say ${phrase} or tap Approve.`, {
            followUpSec: config.approval_window_sec || 15,
          });
          return;
        }
      } else {
        const isApprove = /\b(approve|yes|go ahead|execute|run it|do it|confirm|sure|okay|ok)\b/i.test(lower);
        if (isApprove) {
          tts.playChime("confirm");
          await approveTask(pendingAlert.taskId);
          return;
        }
      }
    }

    // 2. Check completion alert follow-ups ("undo that")
    if (pendingAlert && pendingAlert.kind === "done" && pendingAlert.reversibleSteps > 0) {
      if (/\b(undo|revert|roll back|rollback)\b/i.test(lower)) {
        await undoTask(pendingAlert.taskId);
        return;
      }
    }

    // 3. Global companion voice shortcuts
    if (/\b(open full app|restore app|open workspace|show main)\b/i.test(lower)) {
      window.aegisDesktop?.exitCompanion?.();
      return;
    }
    if (/\b(show thread|open thread|view chat)\b/i.test(lower)) {
      await setUiState("drawer");
      returnToRestingMicMode();
      return;
    }

    // 4. Send as normal user command/question
    sendMessage(text);
  }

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
        drawerWsDot.classList.add("connected");
      };

      sock.onmessage = (ev) => {
        let msg;
        try { msg = JSON.parse(ev.data); } catch { return; }
        handleServerEvent(msg);
      };

      sock.onclose = () => {
        drawerWsDot.classList.remove("connected");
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
        drawerConvTag.textContent = conversationId.slice(0, 8);
      }
      if (Array.isArray(msg.turns) && msg.turns.length && messages.length === 0) {
        messages = msg.turns.map((turn) => ({
          kind: turn.role === "user" ? "user" : "agent",
          text: turn.content,
        }));
        renderMessages();
      }
      const awaiting = (msg.pending_tasks || []).find((pt) => pt.status === "awaiting_approval");
      if (awaiting && awaiting.plan) {
        triggerPermissionAlert(awaiting.id, awaiting.plan, awaiting.plan.summary, false);
      }
    } else if (t === "user_message") {
      conversationId = msg.conversation_id || conversationId;
      drawerConvTag.textContent = conversationId ? conversationId.slice(0, 8) : "Live";
      messages.push({ kind: "user", text: msg.message || "" });
      renderMessages();
    } else if (t === "status") {
      setVisualStatus("thinking", msg.message || "Reasoning…");
    } else if (t === "chat_token") {
      setVisualStatus("thinking", "Responding…");
      if (streamingMsgIdx < 0 || !messages[streamingMsgIdx]) {
        messages.push({ kind: "agent", text: msg.content || "" });
        streamingMsgIdx = messages.length - 1;
      } else {
        messages[streamingMsgIdx].text += msg.content || "";
      }
      renderMessages();
    } else if (t === "chat_complete") {
      activeTaskId = null;
      conversationId = msg.conversation_id || conversationId;
      if (streamingMsgIdx >= 0 && messages[streamingMsgIdx]) {
        messages[streamingMsgIdx].text = msg.reply || messages[streamingMsgIdx].text;
      } else {
        messages.push({ kind: "agent", text: msg.reply || "" });
      }
      streamingMsgIdx = -1;
      renderMessages();
      if (uiState === "orb") {
        unreadCount += 1;
        renderBadge();
      }
      const spoken = msg.spoken_summary || msg.reply || "";
      speakText(spoken, { followUpSec: config.follow_up_window_sec || 12 });
    } else if (t === "plan") {
      conversationId = msg.conversation_id || conversationId;
      activeTaskId = msg.task_id;
      messages.push({ kind: "plan", plan: msg.plan, taskId: msg.task_id });
      renderMessages();
    } else if (t === "permission_required") {
      triggerPermissionAlert(msg.task_id, msg.plan, msg.spoken_prompt, true);
    } else if (t === "task_executing") {
      if (pendingAlert?.taskId === msg.task_id) dismissAlert();
      setVisualStatus("executing", "Executing approved plan…");
    } else if (t === "step_complete") {
      const r = msg.result || {};
      setVisualStatus("executing", `Step ${(msg.step_index ?? 0) + 1}: ${r.tool || "running"}`);
    } else if (t === "execution_complete") {
      activeTaskId = null;
      const report = msg.report || {};
      messages.push({ kind: "report", report, taskId: msg.task_id });
      renderMessages();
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
        msg.reversible_steps || 0
      );
    } else if (t === "rejected") {
      if (pendingAlert?.taskId === msg.task_id) dismissAlert();
      messages.push({ kind: "agent", text: "Plan rejected." });
      renderMessages();
      returnToRestingMicMode();
    } else if (t === "cancelled") {
      activeTaskId = null;
      streamingMsgIdx = -1;
      messages.push({ kind: "agent", text: "Request cancelled." });
      renderMessages();
      returnToRestingMicMode();
    } else if (t === "error") {
      activeTaskId = null;
      streamingMsgIdx = -1;
      messages.push({ kind: "agent", text: `Error: ${msg.message || "Request failed"}` });
      renderMessages();
      speakText(`Error: ${msg.message || "Request failed"}`);
    }
  }

  // ── Alert Cards (Permission & Completion Wake-Ups) ────────────
  function triggerPermissionAlert(taskId, plan, spokenPrompt, shouldSpeak = true) {
    clearTimeout(alertAutoDismissTimer);
    pendingAlert = { kind: "permission", taskId, plan, spokenPrompt };
    const tier = plan?.max_risk_tier || "read_only";
    const isHigh = Boolean(plan?.has_destructive_steps) || tier === "destructive" || tier === "system_mutation";

    alertView.className = `alert-view risk-${tier}`;
    alertBadge.textContent = isHigh ? `${tier.replace("_", " ")}` : "PERMISSION";
    alertTitle.textContent = plan?.goal || "Approval Required";
    alertBody.textContent = plan?.summary || "Confirm to execute planned steps.";
    alertHint.textContent = isHigh
      ? (tier === "destructive" ? '🎙️ Say "confirm delete" or "cancel"' : '🎙️ Say "confirm execution" or "cancel"')
      : '🎙️ Say "approve", "details", or "cancel"';

    alertActions.innerHTML = "";
    const approveBtn = document.createElement("button");
    approveBtn.className = isHigh ? "d-btn danger" : "d-btn primary";
    approveBtn.textContent = isHigh ? "Confirm Execute" : "Approve";
    approveBtn.onclick = () => approveTask(taskId);

    const detailsBtn = document.createElement("button");
    detailsBtn.className = "d-btn";
    detailsBtn.textContent = "Details";
    detailsBtn.onclick = () => setUiState("drawer");

    const rejectBtn = document.createElement("button");
    rejectBtn.className = "d-btn";
    rejectBtn.textContent = "Cancel";
    rejectBtn.onclick = () => rejectTask(taskId);

    alertActions.append(approveBtn, detailsBtn, rejectBtn);
    renderBadge();

    if (config.auto_open_on_approval !== false) {
      setUiState("alert");
    }
    setVisualStatus("alert", plan?.summary || "Permission required");
    if (shouldSpeak && spokenPrompt) {
      speakText(spokenPrompt, {
        chime: "alert",
        followUpSec: config.approval_window_sec || 15,
      });
    }
  }

  function triggerCompletionAlert(taskId, title, summary, spoken, reversibleSteps) {
    clearTimeout(alertAutoDismissTimer);
    pendingAlert = { kind: "done", taskId, summary, reversibleSteps };

    alertView.className = "alert-view kind-done";
    alertBadge.textContent = "DONE";
    alertTitle.textContent = title;
    alertBody.textContent = summary;
    alertHint.textContent = reversibleSteps > 0 ? '🎙️ Say "undo that" or ask a follow-up' : "";

    alertActions.innerHTML = "";
    if (reversibleSteps > 0) {
      const undoBtn = document.createElement("button");
      undoBtn.className = "d-btn";
      undoBtn.textContent = "Undo";
      undoBtn.onclick = () => undoTask(taskId);
      alertActions.appendChild(undoBtn);
    }
    const viewBtn = document.createElement("button");
    viewBtn.className = "d-btn primary";
    viewBtn.textContent = "View Thread";
    viewBtn.onclick = () => setUiState("drawer");
    alertActions.appendChild(viewBtn);

    if (uiState !== "drawer") {
      setUiState("alert");
      alertAutoDismissTimer = setTimeout(() => {
        if (uiState === "alert" && pendingAlert?.kind === "done") {
          dismissAlert();
        }
      }, 9000);
    }
    if (config.auto_speak_completion !== false && spoken) {
      speakText(spoken, {
        chime: "done",
        followUpSec: config.follow_up_window_sec || 12,
      });
    }
  }

  function dismissAlert() {
    clearTimeout(alertAutoDismissTimer);
    pendingAlert = null;
    renderBadge();
    if (uiState === "alert") {
      setUiState("pill");
    }
  }

  alertDismissBtn.onclick = dismissAlert;

  // ── Actions (Chat / Approve / Reject / Undo) ──────────────────
  function sendMessage(text) {
    const clean = (text || "").trim();
    if (!clean) return;
    const taskId = crypto?.randomUUID ? crypto.randomUUID() : `t-${Date.now()}`;
    activeTaskId = taskId;
    streamingMsgIdx = -1;
    messages.push({ kind: "user", text: clean });
    renderMessages();
    setVisualStatus("thinking", "Sending directive…");

    if (chatWs && chatWs.readyState === WebSocket.OPEN) {
      chatWs.send(JSON.stringify({
        type: "chat",
        task_id: taskId,
        message: clean,
        conversation_id: conversationId,
        mode: "auto",
        permission_mode: "ask_each",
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
          mode: "auto",
          permission_mode: "ask_each",
        }),
      }).then((r) => r.json()).then((data) => {
        if (data.mode === "chat") {
          handleServerEvent({ type: "chat_complete", task_id: taskId, conversation_id: data.conversation_id, reply: data.reply });
        } else if (data.plan) {
          handleServerEvent({ type: "plan", task_id: data.task_id, conversation_id: data.conversation_id, plan: data.plan });
          triggerPermissionAlert(data.task_id, data.plan, data.plan.summary, true);
        }
      }).catch(() => {});
    }
  }

  async function approveTask(taskId) {
    dismissAlert();
    setVisualStatus("executing", "Executing plan…");
    if (chatWs && chatWs.readyState === WebSocket.OPEN) {
      chatWs.send(JSON.stringify({ type: "approve", task_id: taskId }));
    } else {
      await fetch(`${API_BASE}/api/approve`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ task_id: taskId }),
      });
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
      messages.push({ kind: "agent", text: `↩️ ${msg}` });
      renderMessages();
      dismissAlert();
      await speakText(msg);
    } catch {}
  }

  // ── Thread Drawer Rendering ───────────────────────────────────
  function renderMessages() {
    drawerMessages.innerHTML = "";
    if (!messages.length) {
      const empty = document.createElement("div");
      empty.className = "d-msg agent";
      empty.textContent = "Standing by. Say your wake word, tap the mic, or type below.";
      drawerMessages.appendChild(empty);
      return;
    }
    for (const m of messages.slice(-40)) {
      const div = document.createElement("div");
      if (m.kind === "user") {
        div.className = "d-msg user";
        div.textContent = m.text;
      } else if (m.kind === "agent") {
        div.className = "d-msg agent";
        div.textContent = m.text;
      } else if (m.kind === "plan") {
        div.className = "d-msg plan";
        const head = document.createElement("div");
        head.className = "d-msg-head";
        head.innerHTML = `<span>PLAN · ${(m.plan?.max_risk_tier || "read_only").toUpperCase()}</span>`;
        const bodyTxt = document.createElement("div");
        bodyTxt.textContent = m.plan?.summary || m.plan?.goal || "";
        div.append(head, bodyTxt);

        const ul = document.createElement("ol");
        ul.className = "d-step-list";
        for (const s of (m.plan?.steps || []).slice(0, 6)) {
          const li = document.createElement("li");
          li.textContent = s.description || s.tool;
          ul.appendChild(li);
        }
        div.appendChild(ul);

        const btnRow = document.createElement("div");
        btnRow.className = "d-btn-row";
        const aBtn = document.createElement("button");
        aBtn.className = "d-btn primary";
        aBtn.textContent = "Approve";
        aBtn.onclick = () => approveTask(m.taskId);
        const rBtn = document.createElement("button");
        rBtn.className = "d-btn";
        rBtn.textContent = "Reject";
        rBtn.onclick = () => rejectTask(m.taskId);
        btnRow.append(aBtn, rBtn);
        div.appendChild(btnRow);
      } else if (m.kind === "report") {
        div.className = "d-msg agent";
        const head = document.createElement("div");
        head.className = "d-msg-head";
        head.innerHTML = `<span>REPORT · ${(m.report?.status || "done").toUpperCase()}</span>`;
        const txt = document.createElement("div");
        txt.textContent = m.report?.synthesis?.summary || `Completed ${m.report?.completed_steps || 0} steps.`;
        div.append(head, txt);
        if ((m.report?.reversible_steps || 0) > 0) {
          const row = document.createElement("div");
          row.className = "d-btn-row";
          const uBtn = document.createElement("button");
          uBtn.className = "d-btn";
          uBtn.textContent = "Undo";
          uBtn.onclick = () => undoTask(m.taskId);
          row.appendChild(uBtn);
          div.appendChild(row);
        }
      }
      drawerMessages.appendChild(div);
    }
    scrollDrawerToBottom();
  }

  function scrollDrawerToBottom() {
    requestAnimationFrame(() => {
      drawerMessages.scrollTop = drawerMessages.scrollHeight;
    });
  }

  // ── UI Button Wiring ──────────────────────────────────────────
  function toggleMicOrBargeIn() {
    if (tts.isSpeaking) {
      openListeningWindow(config.follow_up_window_sec || 12, "Interrupted — listening…");
      return;
    }
    if (aiVisualState === "listening") {
      audioStream.setMode("idle");
      returnToRestingMicMode();
    } else {
      openListeningWindow(config.follow_up_window_sec || 12, "Listening…");
    }
  }

  pillOrbBtn.onclick = toggleMicOrBargeIn;
  pillMicBtn.onclick = toggleMicOrBargeIn;
  drawerMicBtn.onclick = toggleMicOrBargeIn;

  pillMuteBtn.onclick = () => {
    config.voice_muted = !config.voice_muted;
    tts.muted = config.voice_muted;
    if (config.voice_muted) tts.stop();
    pillMuteBtn.textContent = config.voice_muted ? "🔇" : "🔊";
    pillMuteBtn.classList.toggle("muted", config.voice_muted);
    window.aegisDesktop?.syncSharedState?.({ voiceMuted: config.voice_muted });
  };

  pillThreadBtn.onclick = () => setUiState(uiState === "drawer" ? "pill" : "drawer");
  drawerCloseBtn.onclick = () => setUiState("pill");
  pillMinBtn.onclick = () => setUiState("orb");
  pillRestoreBtn.onclick = () => window.aegisDesktop?.exitCompanion?.();
  drawerRestoreBtn.onclick = () => window.aegisDesktop?.exitCompanion?.();
  drawerNewBtn.onclick = () => {
    conversationId = null;
    messages = [];
    drawerConvTag.textContent = "New";
    renderMessages();
  };

  drawerForm.onsubmit = (e) => {
    e.preventDefault();
    const val = drawerInput.value.trim();
    if (!val) return;
    drawerInput.value = "";
    sendMessage(val);
  };

  // ── Electron Shared State & Hotkey Listeners ──────────────────
  window.aegisDesktop?.onSharedState?.((st) => {
    if (typeof st.voiceMuted === "boolean") {
      config.voice_muted = st.voiceMuted;
      tts.muted = st.voiceMuted;
      pillMuteBtn.textContent = st.voiceMuted ? "🔇" : "🔊";
      pillMuteBtn.classList.toggle("muted", st.voiceMuted);
    }
    if (typeof st.dnd === "boolean") {
      config.dnd = st.dnd;
    }
  });

  window.aegisDesktop?.onCompanionEvent?.((evt) => {
    if (!evt) return;
    if (evt.type === "hotkey_ptt") {
      openListeningWindow(config.follow_up_window_sec || 12, "Listening…");
    } else if (evt.type === "toggle_orb") {
      setUiState(uiState === "orb" ? "pill" : "orb");
    } else if (evt.type === "open_drawer") {
      setUiState("drawer");
    } else if (evt.type === "entered_companion") {
      loadStatusAndWarmup();
    }
  });

  // ── Bootstrap Status & Warmup ─────────────────────────────────
  async function loadStatusAndWarmup() {
    try {
      const res = await fetch(`${API_BASE}/api/voice/companion/status`);
      if (res.ok) {
        const data = await res.json();
        config = { ...config, ...(data.config || {}) };
        tts.muted = Boolean(config.voice_muted);
        tts.chimesEnabled = config.chimes_enabled !== false;
        pillMuteBtn.textContent = config.voice_muted ? "🔇" : "🔊";
        pillMuteBtn.classList.toggle("muted", Boolean(config.voice_muted));

        const ww = data.wake_word || {};
        wakeWordEnrolled = Boolean(ww.enrolled);
        wakePhrase = ww.profile?.phrase || "";
        pillWakeTag.textContent = wakeWordEnrolled ? `"${wakePhrase}"` : "";

        // Pre-warm Whisper model so first command/wake check is instant
        fetch(`${API_BASE}/api/voice/warmup?model=${encodeURIComponent(config.whisper_model || "tiny.en")}`, {
          method: "POST",
        }).catch(() => {});

        if ((config.activation_mode === "wake_word" && wakeWordEnrolled) || config.activation_mode === "continuous") {
          try {
            await audioStream.start();
            returnToRestingMicMode();
          } catch {
            setVisualStatus("idle", "Grant mic permission or tap Mic");
          }
        } else {
          setVisualStatus("idle", "Tap mic or press Ctrl+Shift+Space");
        }
      }
    } catch {}
  }

  connectChatWs();
  setUiState("pill");
  renderMessages();
  loadStatusAndWarmup();
})();
