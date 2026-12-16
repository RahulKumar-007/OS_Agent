/**
 * AEGIS Click-Through Screen Overlay Renderer
 * Connects to EventHub (/ws?client=overlay) and Electron IPC to render
 * live status HUD, target highlight rings, and synthetic cursor trails.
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

  let offsetX = 0;
  let offsetY = 0;
  let trailPoints = [];
  let highlightTimer = null;
  let clearTimer = null;
  let ws = null;
  let reconnectTimer = null;
  let reconnectDelay = 1000;

  function resizeCanvas() {
    trailCanvas.width = window.innerWidth;
    trailCanvas.height = window.innerHeight;
  }
  resizeCanvas();
  window.addEventListener("resize", resizeCanvas);

  function showOverlayWindow() {
    document.body.classList.add("overlay-active");
    window.aegisDesktop?.showOverlay?.();
  }

  function clearOverlay(delayMs = 0) {
    clearTimeout(clearTimer);
    const doClear = () => {
      document.body.classList.remove("overlay-active", "overlay-paused");
      hudPill.classList.add("hidden");
      targetBox.classList.add("hidden");
      cursorReticle.classList.add("hidden");
      trailPoints = [];
      ctx.clearRect(0, 0, trailCanvas.width, trailCanvas.height);
      window.aegisDesktop?.hideOverlay?.();
    };
    if (delayMs > 0) {
      clearTimer = setTimeout(doClear, delayMs);
    } else {
      doClear();
    }
  }

  function renderTrailLoop() {
    const now = performance.now();
    trailPoints = trailPoints.filter((p) => now - p.ts < 420);
    ctx.clearRect(0, 0, trailCanvas.width, trailCanvas.height);

    if (trailPoints.length > 1) {
      for (let i = 1; i < trailPoints.length; i++) {
        const p0 = trailPoints[i - 1];
        const p1 = trailPoints[i];
        const age = (now - p1.ts) / 420;
        const alpha = Math.max(0, 1 - age) * 0.72;
        ctx.strokeStyle = `rgba(34, 211, 238, ${alpha.toFixed(2)})`;
        ctx.lineWidth = Math.max(1.2, (1 - age) * 3.5);
        ctx.lineCap = "round";
        ctx.beginPath();
        ctx.moveTo(p0.x, p0.y);
        ctx.lineTo(p1.x, p1.y);
        ctx.stroke();
      }
    }
    requestAnimationFrame(renderTrailLoop);
  }
  requestAnimationFrame(renderTrailLoop);

  function handleOverlayEvent(msg) {
    if (!msg || typeof msg !== "object") return;
    const t = msg.type;

    if (t === "overlay_status") {
      clearTimeout(clearTimer);
      if (msg.active === false) {
        clearOverlay();
        return;
      }
      showOverlayWindow();
      const st = (msg.status || "executing").toLowerCase();
      document.body.classList.toggle("overlay-paused", st === "paused");
      hudPill.classList.remove("hidden", "state-paused", "state-aborted");
      if (st === "paused") {
        hudPill.classList.add("state-paused");
        hudState.textContent = "PAUSED";
      } else if (st === "aborted" || st === "cancelled") {
        hudPill.classList.add("state-aborted");
        hudState.textContent = "STOPPED";
      } else {
        hudState.textContent = "NETRUNNER LIVE";
      }
      hudMsg.textContent = msg.message || "Controlling desktop…";
      if (msg.speed) {
        hudSpeed.textContent = msg.speed;
        hudSpeed.classList.remove("hidden");
      } else {
        hudSpeed.classList.add("hidden");
      }
    } else if (t === "overlay_highlight") {
      clearTimeout(clearTimer);
      clearTimeout(highlightTimer);
      showOverlayWindow();

      const lx = Math.round((msg.x || 0) - offsetX);
      const ly = Math.round((msg.y || 0) - offsetY);
      const w = Math.max(24, Math.round(msg.width || 36));
      const h = Math.max(24, Math.round(msg.height || 36));
      targetBox.style.left = `${lx}px`;
      targetBox.style.top = `${ly}px`;
      targetBox.style.width = `${w}px`;
      targetBox.style.height = `${h}px`;
      targetBox.style.setProperty("--hl-color", msg.color || "#22d3ee");
      if (msg.color) {
        targetBox.style.borderColor = msg.color;
      } else {
        targetBox.style.borderColor = "";
      }
      targetLabel.textContent = msg.label || "";
      targetBox.classList.remove("hidden");

      const dur = Number(msg.duration_ms || 900);
      highlightTimer = setTimeout(() => {
        targetBox.classList.add("hidden");
      }, dur);
    } else if (t === "overlay_cursor") {
      clearTimeout(clearTimer);
      showOverlayWindow();
      const cx = Math.round((msg.x || 0) - offsetX);
      const cy = Math.round((msg.y || 0) - offsetY);
      cursorReticle.style.left = `${cx}px`;
      cursorReticle.style.top = `${cy}px`;
      cursorReticle.classList.remove("hidden");
      trailPoints.push({ x: cx, y: cy, ts: performance.now() });
      if (trailPoints.length > 32) trailPoints.shift();

      if (msg.clicking) {
        cursorReticle.classList.remove("clicking");
        void cursorReticle.offsetWidth;
        cursorReticle.classList.add("clicking");
      }
    } else if (t === "overlay_clear" || t === "cancelled" || t === "user_takeover" || t === "execution_complete" || t === "chat_complete" || t === "rejected") {
      const wasActive = document.body.classList.contains("overlay-active");
      const silentReasons = new Set(["completed", "rejected", "awaiting_approval"]);
      if (wasActive && (t === "user_takeover" || (t === "overlay_clear" && msg.reason && !silentReasons.has(msg.reason)))) {
        hudPill.classList.remove("hidden", "state-paused");
        hudPill.classList.add("state-aborted");
        hudState.textContent = t === "user_takeover" ? "USER CONTROL" : "STOPPED";
        hudMsg.textContent = "Agent yielded control";
        clearOverlay(550);
      } else {
        clearOverlay(wasActive && t !== "rejected" && msg.reason !== "rejected" ? 150 : 0);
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
