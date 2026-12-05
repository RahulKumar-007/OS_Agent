const { app, BrowserWindow, dialog, ipcMain, shell } = require("electron");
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

let mainWindow = null;
let backendProc = null;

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
    title: "AEGIS",
    icon: fs.existsSync(ICON_PATH) ? ICON_PATH : undefined,
    show: false,
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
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

  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    if (url.startsWith("http://") || url.startsWith("https://")) {
      shell.openExternal(url);
    }
    return { action: "deny" };
  });

  mainWindow.loadURL(APP_URL);
}

// IPC handlers
ipcMain.on("aegis:minimize", () => mainWindow?.minimize());
ipcMain.on("aegis:toggleMaximize", () => {
  if (!mainWindow) return;
  if (mainWindow.isMaximized()) mainWindow.unmaximize();
  else mainWindow.maximize();
});
ipcMain.on("aegis:close", () => mainWindow?.close());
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

// Prevent GPU/sandbox glitches on some Linux NVIDIA setups while keeping hardware rendering fast
app.commandLine.appendSwitch("enable-transparent-visuals");
app.commandLine.appendSwitch("disable-gpu-sandbox");

app.whenReady().then(async () => {
  try {
    await ensureBackend();
    createWindow();
  } catch (err) {
    dialog.showErrorBox("AEGIS Startup Error", String(err.stack || err));
    app.quit();
  }
});

app.on("window-all-closed", () => {
  stopBackend();
  app.quit();
});

app.on("will-quit", () => {
  stopBackend();
});
