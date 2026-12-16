/**
 * AEGIS Companion — Visual State, Bounds & Drag/Tap Controller
 */
window.AegisCompanion = window.AegisCompanion || {};

window.AegisCompanion.createUiController = function createUiController(ctx) {
  const { dom, state, callbacks } = ctx;
  let smoothedLevel = 0;

  // Inject compact mini waveform inside pill status row (preserves all existing DOM IDs)
  const pillStatusRow = dom.pillStatusLabel?.parentElement;
  if (pillStatusRow && !pillStatusRow.querySelector(".c-waveform")) {
    const wf = document.createElement("span");
    wf.className = "c-waveform";
    wf.setAttribute("aria-hidden", "true");
    for (let i = 0; i < 4; i++) {
      const bar = document.createElement("span");
      bar.className = "c-wave-bar";
      wf.appendChild(bar);
    }
    if (dom.pillWakeTag && dom.pillWakeTag.parentElement === pillStatusRow) {
      pillStatusRow.insertBefore(wf, dom.pillWakeTag);
    } else {
      pillStatusRow.appendChild(wf);
    }
  }

  async function setUiState(nextState) {
    state.uiState = nextState;
    dom.body.classList.remove("state-orb", "state-pill", "state-drawer", "state-alert");
    dom.body.classList.add(`state-${nextState}`);

    dom.drawerView.classList.toggle("hidden", nextState !== "drawer");
    dom.alertView.classList.toggle("hidden", nextState !== "alert");
    dom.pillView.classList.toggle("hidden", nextState === "orb");

    if (nextState === "drawer" || nextState === "alert") {
      state.unreadCount = 0;
      renderBadge();
    }

    if (window.aegisDesktop?.setCompanionState) {
      try {
        const res = await window.aegisDesktop.setCompanionState(nextState);
        if (res?.anchorSide === "top") {
          dom.body.classList.remove("anchor-bottom");
          dom.body.classList.add("anchor-top");
        } else {
          dom.body.classList.remove("anchor-top");
          dom.body.classList.add("anchor-bottom");
        }
      } catch {}
    }

    if (nextState === "drawer") {
      callbacks.scrollDrawerToBottom(true);
    }
  }

  function setVisualStatus(visualState, subtext = null) {
    state.aiVisualState = visualState;
    const classes = [
      "state-idle",
      "state-wake_armed",
      "state-listening",
      "state-thinking",
      "state-executing",
      "state-speaking",
      "state-alert",
    ];
    const bodyAiClasses = [
      "ai-idle",
      "ai-wake_armed",
      "ai-listening",
      "ai-thinking",
      "ai-executing",
      "ai-speaking",
      "ai-alert",
    ];
    dom.body.classList.remove(...bodyAiClasses);
    dom.body.classList.add(`ai-${visualState}`);

    for (const el of [dom.orbButton, dom.pillOrbBtn]) {
      el.classList.remove(...classes);
      el.classList.add(`state-${visualState}`);
    }

    const labels = {
      idle: "NETRUNNER READY",
      wake_armed: state.wakeWordEnrolled ? `ARMED · "${state.wakePhrase}"` : "NETRUNNER READY",
      listening: "LISTENING…",
      thinking: "ANALYZING…",
      executing: "EXECUTING…",
      speaking: "SPEAKING",
      alert: "ATTENTION",
    };
    dom.pillStatusLabel.textContent = labels[visualState] || "NETRUNNER READY";

    const micActive = visualState === "listening";
    dom.pillMicBtn.classList.toggle("active", micActive);
    dom.drawerMicBtn.classList.toggle("active", micActive);

    if (subtext !== null) {
      dom.pillSubtext.textContent = subtext;
    }
  }

  function setExecControlState(running, paused = false) {
    state.isExecRunning = Boolean(running);
    state.isExecPaused = Boolean(paused);
    if (dom.pillExecControls) dom.pillExecControls.classList.toggle("hidden", !state.isExecRunning);
    if (dom.drawerExecBar) dom.drawerExecBar.classList.toggle("hidden", !state.isExecRunning);
    if (dom.pillPauseBtn) {
      dom.pillPauseBtn.textContent = state.isExecPaused ? "▶" : "⏸";
      dom.pillPauseBtn.title = state.isExecPaused ? "Resume Execution" : "Pause Execution";
    }
    if (dom.drawerPauseBtn) {
      dom.drawerPauseBtn.textContent = state.isExecPaused ? "▶ Resume" : "⏸ Pause";
    }
  }

  function renderBadge() {
    if (state.unreadCount > 0 || state.pendingAlert?.kind === "permission") {
      dom.orbBadge.textContent = state.pendingAlert?.kind === "permission" ? "!" : String(state.unreadCount);
      dom.orbBadge.classList.remove("hidden");
    } else {
      dom.orbBadge.classList.add("hidden");
    }
  }

  function updateLevelRings(level) {
    const raw = Math.max(0, Math.min(1, Number(level) || 0));
    smoothedLevel = smoothedLevel * 0.55 + raw * 0.45;
    const scale = 1 + Math.min(0.36, smoothedLevel * 0.48);
    const alpha = Math.min(0.88, smoothedLevel * 1.15);
    const color = state.aiVisualState === "listening"
      ? `rgba(52, 211, 153, ${alpha.toFixed(3)})`
      : `rgba(56, 189, 248, ${(alpha * 0.65).toFixed(3)})`;
    const glow = smoothedLevel > 0.04
      ? `0 0 ${Math.round(6 + smoothedLevel * 16)}px ${color}`
      : "none";
    for (const ring of [dom.orbLevelRing, dom.pillLevelRing]) {
      if (!ring) continue;
      ring.style.transform = `scale(${scale.toFixed(3)})`;
      ring.style.borderColor = color;
      ring.style.boxShadow = glow;
    }
  }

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

  function bindDragAndContext() {
    makeDraggable(dom.orbButton, () => {
      if (state.pendingAlert) setUiState("alert");
      else setUiState("pill");
    });
    makeDraggable(dom.pillView, (e) => {
      if (e.target.closest("#pillCenter")) {
        setUiState(state.uiState === "drawer" ? "pill" : "drawer");
      }
    });
    makeDraggable(dom.drawerDragHandle, null);

    window.addEventListener("contextmenu", (e) => {
      e.preventDefault();
      window.aegisDesktop?.showCompanionContextMenu?.();
    });
  }

  return {
    setUiState,
    setVisualStatus,
    setExecControlState,
    renderBadge,
    updateLevelRings,
    makeDraggable,
    bindDragAndContext,
  };
};
