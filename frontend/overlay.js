/**
 * AEGIS / NetRunner Click-Through Screen Overlay Renderer
 * Connects to EventHub (/ws?client=overlay) and Electron IPC to render
 * frosted-glass status HUD morphing, spring-eased target highlights,
 * and 60/120fps spring-interpolated cursor reticle & spline trail.
 */
(function initAegisOverlay() {
  const hudPill = document.getElementById("hudPill");
  const hudState = document.getElementById("hudState");
  const hudMsg = document.getElementById("hudMsg");
  const hudSpeed = document.getElementById("hudSpeed");
  const targetBox = document.getElementById("targetBox");
  const targetLabel = document.getElementById("targetLabel");
  const cursorReticle = document.getElementById("cursorReticle");
  const trailCanvas = document.getElementById("trailCanvas");
  const ctx = trailCanvas.getContext("2d");

  const HUD_STATES = [
    "state-idle",
    "state-moving",
    "state-clicking",
    "state-typing",
    "state-thinking",
    "state-done",
    "state-paused",
    "state-aborted",
  ];
  const TRAIL_TTL_MS = 380;

  const reducedMotionQuery = window.matchMedia?.("(prefers-reduced-motion: reduce)") || null;
  let prefersReducedMotion = Boolean(reducedMotionQuery?.matches);
  if (reducedMotionQuery) {
    const onMotionChange = (ev) => {
      prefersReducedMotion = Boolean(ev.matches);
      if (prefersReducedMotion) {
        trailPoints = [];
        clearCanvas();
      }
    };
    if (typeof reducedMotionQuery.addEventListener === "function") {
      reducedMotionQuery.addEventListener("change", onMotionChange);
    } else if (typeof reducedMotionQuery.addListener === "function") {
      reducedMotionQuery.addListener(onMotionChange);
    }
  }

  let offsetX = 0;
  let offsetY = 0;
  let canvasW = window.innerWidth;
  let canvasH = window.innerHeight;
  let trailPoints = [];

  let overlayShown = false;
  let cursorVisible = false;
  let cursorPos = { x: 0, y: 0 };
  let cursorTarget = { x: 0, y: 0 };
  let trailTint = "34, 211, 238";

  let rafId = null;
  let lastFrameTs = 0;
  let highlightTimer = null;
  let highlightHideTimer = null;
  let highlightSeq = 0;
  let clearTimer = null;
  let fadeTimer = null;
  let clickResetTimer = null;
  let ws = null;
  let reconnectTimer = null;
  let reconnectDelay = 1000;

  function clearCanvas() {
    ctx.clearRect(0, 0, canvasW, canvasH);
  }

  function resizeCanvas() {
    const dpr = Math.min(window.devicePixelRatio || 1, 2.5);
    canvasW = window.innerWidth;
    canvasH = window.innerHeight;
    trailCanvas.width = Math.max(1, Math.round(canvasW * dpr));
    trailCanvas.height = Math.max(1, Math.round(canvasH * dpr));
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }
  resizeCanvas();
  window.addEventListener("resize", resizeCanvas);

  function showOverlayWindow() {
    document.body.classList.add("overlay-active");
    if (!overlayShown) {
      overlayShown = true;
      window.aegisDesktop?.showOverlay?.();
    }
  }

  function applyHudState(stateClass, label, message, speed) {
    hudPill.classList.remove("hidden", ...HUD_STATES);
    hudPill.classList.add(stateClass);
    if (!hudPill.classList.contains("is-visible")) {
      void hudPill.offsetWidth;
      hudPill.classList.add("is-visible");
    }
    hudState.textContent = label;
    if (typeof message === "string") {
      hudMsg.textContent = message || "Controlling desktop…";
    }
    if (speed !== undefined) {
      if (speed) {
        hudSpeed.textContent = speed;
        hudSpeed.classList.remove("hidden");
      } else {
        hudSpeed.classList.add("hidden");
      }
    }
  }

  function resolveHudState(rawStatus, rawMessage) {
    const st = String(rawStatus || "executing").toLowerCase();
    const msg = String(rawMessage || "").toLowerCase();

    if (st === "paused") return { cls: "state-paused", label: "PAUSED" };
    if (st === "aborted" || st === "cancelled") return { cls: "state-aborted", label: "STOPPED" };
    if (st === "done" || st === "completed") return { cls: "state-done", label: "DONE" };
    if (st === "idle") return { cls: "state-idle", label: "IDLE" };
    if (st === "dry-run") return { cls: "state-thinking", label: "DRY RUN" };
    if (st === "moving") return { cls: "state-moving", label: "MOVING" };
    if (st === "clicking") return { cls: "state-clicking", label: "CLICKING" };
    if (st === "typing") return { cls: "state-typing", label: "TYPING" };
    if (st === "thinking" || st === "observing") return { cls: "state-thinking", label: "THINKING" };

    if (/\b(click|clicking|activating|double_click|right_click|middle_click)\b/.test(msg)) {
      return { cls: "state-clicking", label: "CLICKING" };
    }
    if (/\b(moving|dragging)\b/.test(msg)) {
      return { cls: "state-moving", label: "MOVING" };
    }
    if (/\b(typing|pressing|scrolling|enter text|entering text)\b/.test(msg)) {
      return { cls: "state-typing", label: "TYPING" };
    }
    return { cls: "state-thinking", label: "THINKING" };
  }

  function hideTargetBox(immediate = false) {
    clearTimeout(highlightTimer);
    clearTimeout(highlightHideTimer);
    highlightSeq += 1;
    const seq = highlightSeq;
    targetBox.classList.remove("is-visible");
    if (immediate || prefersReducedMotion) {
      targetBox.classList.add("hidden");
    } else {
      highlightHideTimer = setTimeout(() => {
        if (seq === highlightSeq) {
          targetBox.classList.add("hidden");
        }
      }, 220);
    }
  }

  function clearOverlay(delayMs = 0) {
    clearTimeout(clearTimer);
    clearTimeout(fadeTimer);

    const doHardClear = () => {
      document.body.classList.remove(
        "overlay-active",
        "overlay-paused",
        "overlay-done",
        "overlay-aborted"
      );
      hudPill.classList.remove("is-visible", ...HUD_STATES);
      hudPill.classList.add("hidden", "state-idle");
      hideTargetBox(true);
      cursorVisible = false;
      cursorReticle.classList.remove("is-visible", "clicking", "btn-right", "btn-middle");
      cursorReticle.classList.add("hidden");
      trailPoints = [];
      clearCanvas();
      if (rafId !== null) {
        cancelAnimationFrame(rafId);
        rafId = null;
      }
      overlayShown = false;
      window.aegisDesktop?.hideOverlay?.();
    };

    if (delayMs > 0 && !prefersReducedMotion) {
      hideTargetBox(false);
      cursorVisible = false;
      cursorReticle.classList.remove("is-visible");
      const fadeLeadMs = Math.min(200, Math.floor(delayMs * 0.45));
      const holdMs = Math.max(0, delayMs - fadeLeadMs);
      fadeTimer = setTimeout(() => {
        document.body.classList.remove("overlay-active");
        hudPill.classList.remove("is-visible");
      }, holdMs);
      clearTimer = setTimeout(doHardClear, delayMs);
    } else {
      doHardClear();
    }
  }

  function drawTrail(now) {
    trailPoints = trailPoints.filter((p) => now - p.ts < TRAIL_TTL_MS);
    clearCanvas();
    if (prefersReducedMotion || trailPoints.length === 0) return;

    const pts = trailPoints.slice();
    const last = pts[pts.length - 1];
    if (Math.hypot(cursorPos.x - last.x, cursorPos.y - last.y) > 0.5) {
      pts.push({ x: cursorPos.x, y: cursorPos.y, ts: now });
    }
    if (pts.length < 2) return;

    ctx.lineCap = "round";
    ctx.lineJoin = "round";

    for (let i = 1; i < pts.length; i++) {
      const p0 = pts[i - 1];
      const p1 = pts[i];
      const next = pts[i + 1];
      const age = Math.min(1, (now - p1.ts) / TRAIL_TTL_MS);
      const progress = i / (pts.length - 1);
      const life = Math.max(0, 1 - age) * (0.25 + 0.75 * progress);

      const mx = next ? (p1.x + next.x) * 0.5 : p1.x;
      const my = next ? (p1.y + next.y) * 0.5 : p1.y;
      const prevMidX = i === 1 ? p0.x : (p0.x + p1.x) * 0.5;
      const prevMidY = i === 1 ? p0.y : (p0.y + p1.y) * 0.5;

      // Soft outer luminous halo
      ctx.strokeStyle = `rgba(${trailTint}, ${(life * 0.24).toFixed(3)})`;
      ctx.lineWidth = Math.max(2, life * 9.5);
      ctx.beginPath();
      ctx.moveTo(prevMidX, prevMidY);
      ctx.quadraticCurveTo(p1.x, p1.y, mx, my);
      ctx.stroke();

      // Crisp inner core filament
      ctx.strokeStyle = `rgba(224, 247, 255, ${(life * 0.78).toFixed(3)})`;
      ctx.lineWidth = Math.max(1.1, life * 3.0);
      ctx.beginPath();
      ctx.moveTo(prevMidX, prevMidY);
      ctx.quadraticCurveTo(p1.x, p1.y, mx, my);
      ctx.stroke();
    }
  }

  function renderFrame(now) {
    rafId = null;
    const dt = lastFrameTs ? Math.min(0.05, Math.max(0.001, (now - lastFrameTs) / 1000)) : 0.016;
    lastFrameTs = now;

    let dist = 0;
    if (cursorVisible) {
      const dx = cursorTarget.x - cursorPos.x;
      const dy = cursorTarget.y - cursorPos.y;
      dist = Math.hypot(dx, dy);
      if (prefersReducedMotion || dist < 0.35) {
        cursorPos.x = cursorTarget.x;
        cursorPos.y = cursorTarget.y;
        dist = 0;
      } else {
        const alpha = 1 - Math.exp(-36 * dt);
        cursorPos.x += dx * alpha;
        cursorPos.y += dy * alpha;
      }
      cursorReticle.style.transform = `translate3d(${cursorPos.x.toFixed(1)}px, ${cursorPos.y.toFixed(1)}px, 0)`;
    }

    drawTrail(now);

    if (trailPoints.length > 0 || (cursorVisible && dist >= 0.35)) {
      rafId = requestAnimationFrame(renderFrame);
    } else {
      lastFrameTs = 0;
    }
  }

  function ensureRenderLoop() {
    if (rafId === null) {
      lastFrameTs = performance.now();
      rafId = requestAnimationFrame(renderFrame);
    }
  }

  function handleOverlayEvent(msg) {
    if (!msg || typeof msg !== "object") return;
    const t = msg.type;

    if (t === "overlay_status") {
      clearTimeout(clearTimer);
      clearTimeout(fadeTimer);
      if (msg.active === false) {
        clearOverlay();
        return;
      }
      showOverlayWindow();
      const st = String(msg.status || "executing").toLowerCase();
      document.body.classList.toggle("overlay-paused", st === "paused");
      document.body.classList.toggle("overlay-done", st === "done" || st === "completed");
      document.body.classList.toggle("overlay-aborted", st === "aborted" || st === "cancelled");

      const resolved = resolveHudState(st, msg.message);
      applyHudState(resolved.cls, resolved.label, msg.message || "Controlling desktop…", msg.speed || "");
    } else if (t === "status") {
      // Update HUD message/thinking state only if overlay is already active
      if (
        document.body.classList.contains("overlay-active") &&
        !document.body.classList.contains("overlay-paused") &&
        !document.body.classList.contains("overlay-aborted") &&
        msg.message
      ) {
        applyHudState("state-thinking", "THINKING", msg.message);
      }
    } else if (t === "overlay_highlight") {
      clearTimeout(clearTimer);
      clearTimeout(fadeTimer);
      clearTimeout(highlightTimer);
      clearTimeout(highlightHideTimer);
      showOverlayWindow();

      const lx = Math.round((msg.x || 0) - offsetX);
      const ly = Math.round((msg.y || 0) - offsetY);
      const w = Math.max(24, Math.round(msg.width || 36));
      const h = Math.max(24, Math.round(msg.height || 36));

      targetBox.style.setProperty("--tx", `${lx}px`);
      targetBox.style.setProperty("--ty", `${ly}px`);
      targetBox.style.width = `${w}px`;
      targetBox.style.height = `${h}px`;
      targetBox.style.setProperty("--hl-color", msg.color || "#22d3ee");
      targetBox.classList.toggle("label-bottom", ly < 34);
      targetLabel.textContent = msg.label || "";

      highlightSeq += 1;
      const seq = highlightSeq;
      const wasHidden = targetBox.classList.contains("hidden");
      if (wasHidden) {
        targetBox.classList.remove("hidden");
        void targetBox.offsetWidth;
      }
      targetBox.classList.add("is-visible");

      const dur = Number(msg.duration_ms || 900);
      highlightTimer = setTimeout(() => {
        if (seq === highlightSeq) {
          hideTargetBox(false);
        }
      }, dur);
    } else if (t === "overlay_cursor") {
      clearTimeout(clearTimer);
      clearTimeout(fadeTimer);
      showOverlayWindow();

      const cx = Math.round((msg.x || 0) - offsetX);
      const cy = Math.round((msg.y || 0) - offsetY);
      const btn = String(msg.button || "left").toLowerCase();

      cursorReticle.classList.toggle("btn-right", btn === "right");
      cursorReticle.classList.toggle("btn-middle", btn === "middle");
      trailTint = btn === "right" ? "129, 140, 248" : btn === "middle" ? "251, 191, 36" : "34, 211, 238";

      const wasHidden = !cursorVisible || cursorReticle.classList.contains("hidden");
      if (wasHidden) {
        cursorPos.x = cx;
        cursorPos.y = cy;
        cursorReticle.style.transform = `translate3d(${cx}px, ${cy}px, 0)`;
        cursorReticle.classList.remove("hidden");
        void cursorReticle.offsetWidth;
        cursorReticle.classList.add("is-visible");
        cursorVisible = true;
      }
      cursorTarget.x = cx;
      cursorTarget.y = cy;

      if (!prefersReducedMotion) {
        const now = performance.now();
        const prevPt = trailPoints[trailPoints.length - 1];
        if (!prevPt || msg.clicking || Math.hypot(cx - prevPt.x, cy - prevPt.y) >= 1.5) {
          trailPoints.push({ x: cx, y: cy, ts: now });
          if (trailPoints.length > 28) trailPoints.shift();
        }
      }

      if (msg.clicking) {
        clearTimeout(clickResetTimer);
        cursorReticle.classList.remove("clicking");
        void cursorReticle.offsetWidth;
        cursorReticle.classList.add("clicking");
        clickResetTimer = setTimeout(() => {
          cursorReticle.classList.remove("clicking");
        }, 640);

        if (
          !hudPill.classList.contains("hidden") &&
          !document.body.classList.contains("overlay-paused") &&
          !document.body.classList.contains("overlay-aborted")
        ) {
          applyHudState("state-clicking", "CLICKING", undefined, msg.speed);
        }
      } else if (
        !hudPill.classList.contains("hidden") &&
        !document.body.classList.contains("overlay-paused") &&
        !document.body.classList.contains("overlay-aborted") &&
        !document.body.classList.contains("overlay-done")
      ) {
        applyHudState("state-moving", "MOVING", undefined, msg.speed);
      }

      ensureRenderLoop();
    } else if (
      t === "overlay_clear" ||
      t === "cancelled" ||
      t === "user_takeover" ||
      t === "execution_complete" ||
      t === "chat_complete" ||
      t === "rejected"
    ) {
      const wasActive = document.body.classList.contains("overlay-active");
      const reason = String(msg.reason || "");
      const silentReasons = new Set(["completed", "rejected", "awaiting_approval"]);

      if (t === "rejected" || reason === "rejected" || reason === "awaiting_approval") {
        clearOverlay(0);
      } else if (wasActive && (t === "user_takeover" || (t === "overlay_clear" && reason && !silentReasons.has(reason)))) {
        document.body.classList.remove("overlay-paused", "overlay-done");
        document.body.classList.add("overlay-aborted");
        applyHudState(
          "state-aborted",
          t === "user_takeover" ? "USER CONTROL" : "STOPPED",
          t === "user_takeover" ? "Agent yielded control" : "Execution stopped",
          ""
        );
        clearOverlay(550);
      } else if (wasActive && (reason === "completed" || t === "execution_complete" || t === "chat_complete")) {
        document.body.classList.remove("overlay-paused", "overlay-aborted");
        document.body.classList.add("overlay-done");
        applyHudState("state-done", "DONE", "Task complete", "");
        clearOverlay(420);
      } else {
        clearOverlay(wasActive ? 150 : 0);
      }
    }
  }

  // Electron IPC bounds & emergency events
  window.aegisDesktop?.onOverlayBounds?.((b) => {
    if (b && typeof b.x === "number" && typeof b.y === "number") {
      offsetX = b.x;
      offsetY = b.y;
    }
  });
  window.aegisDesktop?.onOverlayEvent?.((evt) => {
    handleOverlayEvent(evt);
  });
  if (window.aegisDesktop?.getOverlayBounds) {
    window.aegisDesktop.getOverlayBounds().then((b) => {
      if (b && typeof b.x === "number" && typeof b.y === "number") {
        offsetX = b.x;
        offsetY = b.y;
      }
    }).catch(() => {});
  }

  async function connectWs() {
    if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) {
      return;
    }
    try {
      const wsUrl = await window.aegisWsUrl("/ws?client=overlay");
      const sock = new WebSocket(wsUrl);
      ws = sock;
      sock.onopen = () => {
        reconnectDelay = 1000;
      };
      sock.onmessage = (ev) => {
        try {
          handleOverlayEvent(JSON.parse(ev.data));
        } catch {}
      };
      sock.onclose = () => {
        ws = null;
        clearTimeout(reconnectTimer);
        const d = reconnectDelay;
        reconnectDelay = Math.min(reconnectDelay * 2, 15000);
        reconnectTimer = setTimeout(connectWs, d);
      };
    } catch {}
  }

  connectWs();
})();
