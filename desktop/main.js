const {
  app,
  BrowserWindow,
  Menu,
  Tray,
  dialog,
  globalShortcut,
  ipcMain,
  nativeImage,
  screen,
  session,
  shell,
} = require("electron");
const { spawn } = require("child_process");
const crypto = require("crypto");
const fs = require("fs");
const http = require("http");
const path = require("path");

const ROOT_DIR = path.resolve(__dirname, "..");
const BACKEND_DIR = path.join(ROOT_DIR, "backend");
const VENV_PY = path.join(BACKEND_DIR, "venv", "bin", "python");
const ICON_PATH = path.join(ROOT_DIR, "frontend", "assets", "aegis.svg");
const APP_URL = process.env.AEGIS_URL || "http://127.0.0.1:8000";
const SESSION_TOKEN = process.env.AEGIS_API_TOKEN || crypto.randomBytes(32).toString("hex");

const COMPANION_SIZES = {
  orb: { width: 72, height: 72 },
  pill: { width: 464, height: 84 },
  drawer: { width: 404, height: 504 },
  alert: { width: 464, height: 262 },
};

let mainWindow = null;
let companionWindow = null;
let overlayWindow = null;
let lastOverlayBounds = null;
let tray = null;
let backendProc = null;
let isQuitting = false;

let companionState = "pill";
let anchorRect = null; // tracks pill/orb screen rect so drawer/alert expand cleanly
let sharedUiState = {
  companionActive: false,
  voiceMuted: false,
  dnd: false,
  micState: "idle",
  conversationId: null,
  executionMode: "auto",
  permissionMode: "ask_each",
};

function getBoundsStorePath() {
  return path.join(app.getPath("userData"), "companion-bounds.json");
}

function loadSavedAnchor() {
  try {
    const p = getBoundsStorePath();
    if (fs.existsSync(p)) {
      const data = JSON.parse(fs.readFileSync(p, "utf8"));
      if (typeof data.x === "number" && typeof data.y === "number") {
        return data;
      }
    }
  } catch {}
  const wa = screen.getPrimaryDisplay().workArea;
  const sz = COMPANION_SIZES.pill;
  return {
    x: wa.x + wa.width - sz.width - 24,
    y: wa.y + wa.height - sz.height - 24,
    state: "pill",
  };
}

function saveAnchor(data) {
  try {
    fs.mkdirSync(app.getPath("userData"), { recursive: true });
    fs.writeFileSync(getBoundsStorePath(), JSON.stringify(data, null, 2));
  } catch {}
}

function clampToWorkArea(x, y, width, height) {
  const display = screen.getDisplayNearestPoint({
    x: Math.round(x + width / 2),
    y: Math.round(y + height / 2),
  });
  const wa = display.workArea;
  const clampedX = Math.max(wa.x + 8, Math.min(x, wa.x + wa.width - width - 8));
  const clampedY = Math.max(wa.y + 8, Math.min(y, wa.y + wa.height - height - 8));
  return { x: Math.round(clampedX), y: Math.round(clampedY), workArea: wa };
}

function broadcastSharedState() {
  for (const win of [mainWindow, companionWindow]) {
    if (win && !win.isDestroyed()) {
      win.webContents.send("aegis:sharedState", sharedUiState);
    }
  }
  rebuildTrayMenu();
}

function sendCompanionEvent(evt) {
  if (companionWindow && !companionWindow.isDestroyed()) {
    companionWindow.webContents.send("aegis:companionEvent", evt);
  }
}

function checkHealth() {
  return new Promise((resolve) => {
    const req = http.get(`${APP_URL}/health`, { timeout: 800 }, (res) => {
      res.resume();
      resolve(res.statusCode === 200);
    });
    req.on("error", () => resolve(false));
    req.on("timeout", () => {
      req.destroy();
      resolve(false);
    });
  });
}

async function ensureBackend() {
  if (await checkHealth()) return;

  const pyExe = fs.existsSync(VENV_PY) ? VENV_PY : "python3";
  backendProc = spawn(
    pyExe,
    ["-m", "uvicorn", "main:app", "--host", "127.0.0.1", "--port", "8000"],
    {
      cwd: BACKEND_DIR,
      env: { ...process.env, AEGIS_API_TOKEN: SESSION_TOKEN },
      stdio: ["ignore", "ignore", "pipe"],
      detached: true,
    }
  );

  let stderrBuf = "";
  backendProc.stderr.on("data", (chunk) => {
    if (stderrBuf.length < 4096) stderrBuf += chunk.toString();
  });

  const deadline = Date.now() + 25000;
  while (Date.now() < deadline) {
    if (await checkHealth()) return;
    if (backendProc.exitCode !== null) {
      throw new Error(`AEGIS backend exited (${backendProc.exitCode}):\n${stderrBuf}`);
    }
    await new Promise((r) => setTimeout(r, 200));
  }
  throw new Error("Timed out waiting for AEGIS backend on :8000");
}

function stopBackend() {
  if (!backendProc || backendProc.exitCode !== null) return;
  try {
    process.kill(-backendProc.pid, "SIGTERM");
  } catch {
    try {
      backendProc.kill("SIGTERM");
    } catch {}
  }
  backendProc = null;
}

function createWindow() {
  mainWindow = new BrowserWindow({
    width: 1380,
    height: 860,
    minWidth: 960,
    minHeight: 620,
    frame: false,
    backgroundColor: "#090b10",
    title: "NetRunner",
    icon: fs.existsSync(ICON_PATH) ? ICON_PATH : undefined,
    show: false,
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      backgroundThrottling: false,
    },
  });

  mainWindow.once("ready-to-show", () => {
    mainWindow.show();
  });

  if (process.env.AEGIS_CAPTURE_AND_QUIT) {
    mainWindow.webContents.on("did-finish-load", () => {
      setTimeout(async () => {
        try {
          const info = await mainWindow.webContents.executeJavaScript(
            `({
              title: document.title,
              native: !!window.aegisDesktop?.isNative,
              hasAlpine: typeof window.Alpine !== 'undefined',
              heroTitle: document.querySelector('.welcome-title')?.textContent?.trim() || '',
              navCount: document.querySelectorAll('.nav-item').length,
              bg: getComputedStyle(document.body).backgroundColor
            })`,
            true
          );
          console.log("ELECTRON_DOM_CHECK:", JSON.stringify(info));
          const image = await mainWindow.webContents.capturePage();
          fs.writeFileSync(process.env.AEGIS_CAPTURE_AND_QUIT, image.toPNG());
          console.log("CAPTURED:", process.env.AEGIS_CAPTURE_AND_QUIT);
        } catch (err) {
          console.error("CAPTURE_ERR:", err);
        } finally {
          stopBackend();
          app.quit();
        }
      }, 1200);
    });
  }

  mainWindow.on("maximize", () => {
    mainWindow?.webContents.executeJavaScript(
      "document.documentElement.classList.add('aegis-maximized');",
      true
    ).catch(() => {});
  });
  mainWindow.on("unmaximize", () => {
    mainWindow?.webContents.executeJavaScript(
      "document.documentElement.classList.remove('aegis-maximized');",
      true
    ).catch(() => {});
  });

  mainWindow.on("close", () => {
    isQuitting = true;
    if (companionWindow && !companionWindow.isDestroyed()) {
      companionWindow.destroy();
      companionWindow = null;
    }
    if (overlayWindow && !overlayWindow.isDestroyed()) {
      overlayWindow.destroy();
      overlayWindow = null;
    }
  });

  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    if (url.startsWith("http://") || url.startsWith("https://")) {
      shell.openExternal(url);
    }
    return { action: "deny" };
  });

  mainWindow.loadURL(APP_URL);
}

function createCompanionWindow() {
  if (companionWindow && !companionWindow.isDestroyed()) return companionWindow;

  const saved = loadSavedAnchor();
  const initSize = COMPANION_SIZES[saved.state] || COMPANION_SIZES.pill;
  const clamped = clampToWorkArea(saved.x, saved.y, initSize.width, initSize.height);
  anchorRect = { x: clamped.x, y: clamped.y, width: initSize.width, height: initSize.height };

  companionWindow = new BrowserWindow({
    x: clamped.x,
    y: clamped.y,
    width: initSize.width,
    height: initSize.height,
    frame: false,
    transparent: true,
    backgroundColor: "#00000000",
    alwaysOnTop: true,
    focusable: false,
    skipTaskbar: true,
    resizable: false,
    hasShadow: false,
    title: "NetRunner Companion",
    icon: fs.existsSync(ICON_PATH) ? ICON_PATH : undefined,
    show: false,
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      backgroundThrottling: false,
    },
  });

  try {
    companionWindow.setAlwaysOnTop(true, "floating");
    companionWindow.setVisibleOnAllWorkspaces(true, { visibleOnFullScreen: true });
  } catch {}

  companionWindow.on("close", (e) => {
    if (!isQuitting) {
      e.preventDefault();
      exitCompanionMode();
    }
  });

  companionWindow.webContents.setWindowOpenHandler(({ url }) => {
    if (url.startsWith("http://") || url.startsWith("https://")) {
      shell.openExternal(url);
    }
    return { action: "deny" };
  });

  companionWindow.loadURL(`${APP_URL}/companion.html`);
  return companionWindow;
}

function createOverlayWindow() {
  if (overlayWindow && !overlayWindow.isDestroyed()) return overlayWindow;

  const wa = screen.getPrimaryDisplay().workArea;
  overlayWindow = new BrowserWindow({
    x: wa.x,
    y: wa.y,
    width: wa.width,
    height: wa.height,
    frame: false,
    transparent: true,
    backgroundColor: "#00000000",
    focusable: false,
    skipTaskbar: true,
    alwaysOnTop: true,
    hasShadow: false,
    resizable: false,
    movable: false,
    enableLargerThanScreen: true,
    show: false,
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      backgroundThrottling: false,
    },
  });

  overlayWindow.setIgnoreMouseEvents(true);
  try {
    overlayWindow.setAlwaysOnTop(true, "screen-saver");
    overlayWindow.setVisibleOnAllWorkspaces(true, { visibleOnFullScreen: true });
  } catch {}

  overlayWindow.on("closed", () => {
    overlayWindow = null;
    lastOverlayBounds = null;
  });

  overlayWindow.webContents.on("did-finish-load", () => {
    if (overlayWindow && !overlayWindow.isDestroyed()) {
      const bounds = screen.getPrimaryDisplay().workArea;
      lastOverlayBounds = { x: bounds.x, y: bounds.y, width: bounds.width, height: bounds.height };
      overlayWindow.webContents.send("aegis:overlayBounds", bounds);
    }
  });

  overlayWindow.loadURL(`${APP_URL}/overlay.html`);
  return overlayWindow;
}

function syncOverlayBounds(win, wa) {
  const same =
    lastOverlayBounds &&
    lastOverlayBounds.x === wa.x &&
    lastOverlayBounds.y === wa.y &&
    lastOverlayBounds.width === wa.width &&
    lastOverlayBounds.height === wa.height;
  if (!same) {
    lastOverlayBounds = { x: wa.x, y: wa.y, width: wa.width, height: wa.height };
    win.setBounds(lastOverlayBounds);
    win.webContents.send("aegis:overlayBounds", wa);
  }
}

function showOverlayWindow() {
  const win = createOverlayWindow();
  const wa = screen.getPrimaryDisplay().workArea;
  try {
    const wasVisible = win.isVisible();
    syncOverlayBounds(win, wa);
    if (!wasVisible) {
      win.setIgnoreMouseEvents(true);
      win.setAlwaysOnTop(true, "screen-saver");
      win.showInactive();
    }
  } catch {}
}

function hideOverlayWindow() {
  if (overlayWindow && !overlayWindow.isDestroyed() && overlayWindow.isVisible()) {
    overlayWindow.hide();
  }
}

function setGuiControlActive(active) {
  if (active) {
    if (mainWindow && !mainWindow.isDestroyed() && !mainWindow.isMinimized()) {
      mainWindow.minimize();
    }
    if (!sharedUiState.companionActive) {
      enterCompanionMode({ inactive: true });
    } else if (companionWindow && !companionWindow.isDestroyed() && !companionWindow.isVisible()) {
      companionWindow.showInactive();
    }
    showOverlayWindow();
  } else {
    hideOverlayWindow();
  }
}

function triggerEmergencyAbort(reason = "global_hotkey") {
  return new Promise((resolve) => {
    try {
      const targetUrl = new URL(`${APP_URL}/api/desktop/abort?reason=${encodeURIComponent(reason)}`);
      const req = http.request(
        {
          hostname: targetUrl.hostname,
          port: targetUrl.port || 8000,
          path: `${targetUrl.pathname}${targetUrl.search}`,
          method: "POST",
          timeout: 1500,
          headers: {
            Authorization: `Bearer ${SESSION_TOKEN}`,
          },
        },
        (res) => {
          res.resume();
          resolve(res.statusCode === 200);
        }
      );
      req.on("error", () => resolve(false));
      req.on("timeout", () => {
        req.destroy();
        resolve(false);
      });
      req.end();
    } catch {
      resolve(false);
    }

    if (overlayWindow && !overlayWindow.isDestroyed()) {
      overlayWindow.webContents.send("aegis:overlayEvent", { type: "overlay_clear", reason });
    }
    sendCompanionEvent({ type: "hotkey_abort", reason });
  });
}

function applyCompanionStateBounds(nextState) {
  const win = createCompanionWindow();
  const prevState = companionState;
  const curBounds = win.getBounds();
  if (prevState === "pill" || prevState === "orb") {
    anchorRect = { ...curBounds };
  }
  const base = anchorRect || curBounds;
  const targetSize = COMPANION_SIZES[nextState] || COMPANION_SIZES.pill;
  companionState = nextState;
  try {
    win.setFocusable(nextState === "drawer");
  } catch {}

  const display = screen.getDisplayNearestPoint({
    x: Math.round(base.x + base.width / 2),
    y: Math.round(base.y + base.height / 2),
  });
  const wa = display.workArea;
  const isBottomHalf = base.y + base.height / 2 > wa.y + wa.height / 2;

  // Keep right edge aligned if near right half, left edge if near left half
  const isRightHalf = base.x + base.width / 2 > wa.x + wa.width / 2;
  let nextX = isRightHalf ? base.x + base.width - targetSize.width : base.x;
  let nextY = isBottomHalf ? base.y + base.height - targetSize.height : base.y;

  const clamped = clampToWorkArea(nextX, nextY, targetSize.width, targetSize.height);
  win.setBounds({
    x: clamped.x,
    y: clamped.y,
    width: targetSize.width,
    height: targetSize.height,
  });

  return {
    state: nextState,
    anchorSide: isBottomHalf ? "bottom" : "top",
    bounds: win.getBounds(),
  };
}

function enterCompanionMode({ inactive = false } = {}) {
  const win = createCompanionWindow();
  sharedUiState.companionActive = true;
  if (mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.minimize();
  }
  const reveal = () => {
    if (inactive) win.showInactive();
    else win.show();
    try {
      win.setAlwaysOnTop(true, "floating");
    } catch {}
    broadcastSharedState();
    sendCompanionEvent({ type: "entered_companion" });
  };
  if (win.webContents.isLoading()) {
    win.webContents.once("did-finish-load", reveal);
  } else {
    reveal();
  }
}

function exitCompanionMode() {
  sharedUiState.companionActive = false;
  if (companionWindow && !companionWindow.isDestroyed()) {
    companionWindow.hide();
  }
  if (mainWindow && !mainWindow.isDestroyed()) {
    if (mainWindow.isMinimized()) mainWindow.restore();
    mainWindow.show();
    mainWindow.focus();
  }
  broadcastSharedState();
}

function toggleCompanionMode() {
  if (sharedUiState.companionActive) {
    exitCompanionMode();
  } else {
    enterCompanionMode();
  }
}

function createTray() {
  if (process.env.AEGIS_CAPTURE_AND_QUIT) return;
  try {
    let icon = fs.existsSync(ICON_PATH) ? nativeImage.createFromPath(ICON_PATH) : nativeImage.createEmpty();
    if (icon.isEmpty()) {
      // Fallback 16x16 indigo square icon so Tray works across Linux desktop environments
      const pngBase64 =
        "iVBORw0KGgoAAAANSUhEUgAAABAAAAAQCAYAAAAf8/9hAAAAKUlEQVR42mNgGAWjAA+oYGBg+M+ABpgYGBgY/zOQAsbUAKOAUUAcAAAv9g0R6W8qkgAAAABJRU5ErkJggg==";
      icon = nativeImage.createFromDataURL(`data:image/png;base64,${pngBase64}`);
    }
    tray = new Tray(icon.resize({ width: 18, height: 18 }));
    tray.setToolTip("NetRunner — Autonomous OS Intelligence");
    tray.on("click", () => toggleCompanionMode());
    rebuildTrayMenu();
  } catch (err) {
    console.warn("Tray unavailable:", err.message);
  }
}

function rebuildTrayMenu() {
  if (!tray) return;
  const menu = Menu.buildFromTemplate([
    {
      label: sharedUiState.companionActive ? "Restore Full NetRunner" : "Enable Companion Mode",
      click: () => toggleCompanionMode(),
    },
    {
      label: "Push-to-Talk Voice (Ctrl+Shift+Space)",
      click: () => sendCompanionEvent({ type: "hotkey_ptt" }),
    },
    { type: "separator" },
    {
      label: "Mute Assistant Voice",
      type: "checkbox",
      checked: Boolean(sharedUiState.voiceMuted),
      click: (item) => {
        sharedUiState.voiceMuted = item.checked;
        broadcastSharedState();
      },
    },
    {
      label: "Do Not Disturb (Silent Alerts)",
      type: "checkbox",
      checked: Boolean(sharedUiState.dnd),
      click: (item) => {
        sharedUiState.dnd = item.checked;
        broadcastSharedState();
      },
    },
    { type: "separator" },
    {
      label: "Show Workspace",
      click: () => exitCompanionMode(),
    },
    {
      label: "Quit NetRunner",
      click: () => {
        isQuitting = true;
        app.quit();
      },
    },
  ]);
  tray.setContextMenu(menu);
}

function registerShortcuts() {
  try {
    globalShortcut.register("CommandOrControl+Shift+A", () => {
      toggleCompanionMode();
    });
    globalShortcut.register("CommandOrControl+Shift+Space", () => {
      if (!sharedUiState.companionActive) {
        enterCompanionMode();
      }
      sendCompanionEvent({ type: "hotkey_ptt" });
    });
    globalShortcut.register("CommandOrControl+Shift+X", () => {
      triggerEmergencyAbort("global_hotkey");
    });
  } catch (err) {
    console.warn("Global shortcut registration failed:", err.message);
  }
}

// IPC handlers
ipcMain.on("aegis:minimize", () => mainWindow?.minimize());
ipcMain.on("aegis:toggleMaximize", () => {
  if (!mainWindow) return;
  if (mainWindow.isMaximized()) mainWindow.unmaximize();
  else mainWindow.maximize();
});
ipcMain.on("aegis:close", () => {
  isQuitting = true;
  mainWindow?.close();
});
ipcMain.on("aegis:openExternal", (_ev, url) => {
  if (typeof url === "string" && /^https?:\/\//i.test(url)) {
    shell.openExternal(url);
  }
});
ipcMain.handle("aegis:pickFolder", async (_ev, title) => {
  const res = await dialog.showOpenDialog(mainWindow, {
    title: title || "Select Folder",
    properties: ["openDirectory"],
  });
  return res.canceled ? null : res.filePaths[0] || null;
});
ipcMain.handle("aegis:getToken", () => SESSION_TOKEN);
ipcMain.handle("aegis:pickFile", async (_ev, title) => {
  const res = await dialog.showOpenDialog(mainWindow, {
    title: title || "Select File",
    properties: ["openFile"],
  });
  return res.canceled ? null : res.filePaths[0] || null;
});

// Companion IPC handlers
ipcMain.on("aegis:enterCompanion", () => enterCompanionMode());
ipcMain.on("aegis:exitCompanion", () => exitCompanionMode());
ipcMain.on("aegis:toggleCompanion", () => toggleCompanionMode());
ipcMain.handle("aegis:companionSetState", (_ev, nextState) => applyCompanionStateBounds(nextState));
ipcMain.on("aegis:companionMoveTo", (_ev, { x, y }) => {
  if (!companionWindow || companionWindow.isDestroyed()) return;
  const b = companionWindow.getBounds();
  const clamped = clampToWorkArea(x, y, b.width, b.height);
  companionWindow.setPosition(clamped.x, clamped.y, false);
  if (companionState === "pill" || companionState === "orb") {
    anchorRect = { x: clamped.x, y: clamped.y, width: b.width, height: b.height };
  }
});
ipcMain.handle("aegis:companionSnap", () => {
  if (!companionWindow || companionWindow.isDestroyed()) return null;
  const b = companionWindow.getBounds();
  const display = screen.getDisplayNearestPoint({
    x: Math.round(b.x + b.width / 2),
    y: Math.round(b.y + b.height / 2),
  });
  const wa = display.workArea;
  let sx = b.x;
  let sy = b.y;
  const snapThresh = 22;
  const margin = 16;

  if (Math.abs(sx - wa.x) < snapThresh) sx = wa.x + margin;
  else if (Math.abs(wa.x + wa.width - (sx + b.width)) < snapThresh) sx = wa.x + wa.width - b.width - margin;

  if (Math.abs(sy - wa.y) < snapThresh) sy = wa.y + margin;
  else if (Math.abs(wa.y + wa.height - (sy + b.height)) < snapThresh) sy = wa.y + wa.height - b.height - margin;

  const clamped = clampToWorkArea(sx, sy, b.width, b.height);
  companionWindow.setPosition(clamped.x, clamped.y, false);
  if (companionState === "pill" || companionState === "orb") {
    anchorRect = { x: clamped.x, y: clamped.y, width: b.width, height: b.height };
    saveAnchor({ x: clamped.x, y: clamped.y, state: companionState });
  }
  return companionWindow.getBounds();
});
ipcMain.handle("aegis:companionGetBounds", () => {
  if (!companionWindow || companionWindow.isDestroyed()) return null;
  return companionWindow.getBounds();
});
ipcMain.on("aegis:syncSharedState", (_ev, patch) => {
  if (patch && typeof patch === "object") {
    sharedUiState = { ...sharedUiState, ...patch };
    broadcastSharedState();
  }
});
ipcMain.handle("aegis:getSharedState", () => sharedUiState);

// Overlay & GUI Control IPC handlers
ipcMain.on("aegis:overlayShow", () => showOverlayWindow());
ipcMain.on("aegis:overlayHide", () => hideOverlayWindow());
ipcMain.handle("aegis:overlayGetBounds", () => screen.getPrimaryDisplay().workArea);
ipcMain.on("aegis:setGuiControlActive", (_ev, active) => setGuiControlActive(Boolean(active)));
ipcMain.handle("aegis:abortDesktopAgent", (_ev, reason) => triggerEmergencyAbort(reason || "ui_stop"));
ipcMain.on("aegis:companionContextMenu", (ev) => {
  const menu = Menu.buildFromTemplate([
    {
      label: companionState === "orb" ? "Expand Pill" : "Minimize to Orb",
      click: () => sendCompanionEvent({ type: "toggle_orb" }),
    },
    {
      label: "View Active Thread",
      click: () => sendCompanionEvent({ type: "open_drawer" }),
    },
    {
      label: "Talk Now (PTT)",
      click: () => sendCompanionEvent({ type: "hotkey_ptt" }),
    },
    { type: "separator" },
    {
      label: sharedUiState.voiceMuted ? "Unmute Assistant Voice" : "Mute Assistant Voice",
      click: () => {
        sharedUiState.voiceMuted = !sharedUiState.voiceMuted;
        broadcastSharedState();
      },
    },
    {
      label: sharedUiState.dnd ? "Disable Do Not Disturb" : "Do Not Disturb",
      click: () => {
        sharedUiState.dnd = !sharedUiState.dnd;
        broadcastSharedState();
      },
    },
    { type: "separator" },
    {
      label: "Restore Full NetRunner",
      click: () => exitCompanionMode(),
    },
  ]);
  menu.popup({ window: BrowserWindow.fromWebContents(ev.sender) });
});

// Prevent GPU/sandbox glitches on some Linux NVIDIA setups while keeping hardware rendering fast
app.commandLine.appendSwitch("enable-transparent-visuals");
app.commandLine.appendSwitch("disable-gpu-sandbox");

app.whenReady().then(async () => {
  try {
    await session.defaultSession.clearCache().catch(() => {});
    await ensureBackend();
    createWindow();
    createOverlayWindow();
    if (!process.env.AEGIS_CAPTURE_AND_QUIT) {
      createCompanionWindow();
    }
    createTray();
    registerShortcuts();
    screen.on("display-metrics-changed", () => {
      if (overlayWindow && !overlayWindow.isDestroyed()) {
        syncOverlayBounds(overlayWindow, screen.getPrimaryDisplay().workArea);
      }
    });
  } catch (err) {
    dialog.showErrorBox("NetRunner Startup Error", String(err.stack || err));
    app.quit();
  }
});

app.on("window-all-closed", () => {
  stopBackend();
  app.quit();
});

app.on("will-quit", () => {
  globalShortcut.unregisterAll();
  stopBackend();
});
