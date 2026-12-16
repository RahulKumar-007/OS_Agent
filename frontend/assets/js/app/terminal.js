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
      term.write("\x1b[1;36m║   NetRunner Interactive Terminal      ║\x1b[0m\r\n");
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
