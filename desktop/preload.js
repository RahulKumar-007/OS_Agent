const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("aegisDesktop", {
  isNative: true,
  platform: process.platform,
  sessionType: process.env.XDG_SESSION_TYPE || "",
  minimize: () => ipcRenderer.send("aegis:minimize"),
  toggleMaximize: () => ipcRenderer.send("aegis:toggleMaximize"),
  close: () => ipcRenderer.send("aegis:close"),
  startDrag: () => {}, // Handled natively or via companionMove IPC
  openExternal: (url) => ipcRenderer.send("aegis:openExternal", url),
  pickFolder: (title) => ipcRenderer.invoke("aegis:pickFolder", title),
  pickFile: (title) => ipcRenderer.invoke("aegis:pickFile", title),
  getAuthToken: () => ipcRenderer.invoke("aegis:getToken"),

  // Companion Mode APIs
  enterCompanion: () => ipcRenderer.send("aegis:enterCompanion"),
  exitCompanion: () => ipcRenderer.send("aegis:exitCompanion"),
  toggleCompanion: () => ipcRenderer.send("aegis:toggleCompanion"),
  sendToBackground: () => ipcRenderer.send("aegis:sendToBackground"),
  openWorkspaceView: (view) => ipcRenderer.send("aegis:openWorkspaceView", view || "live"),
  setCompanionState: (state) => ipcRenderer.invoke("aegis:companionSetState", state),
  moveCompanionTo: (x, y) => ipcRenderer.send("aegis:companionMoveTo", { x, y }),
  snapCompanion: () => ipcRenderer.invoke("aegis:companionSnap"),
  getCompanionBounds: () => ipcRenderer.invoke("aegis:companionGetBounds"),
  syncSharedState: (patch) => ipcRenderer.send("aegis:syncSharedState", patch),
  getSharedState: () => ipcRenderer.invoke("aegis:getSharedState"),
  showCompanionContextMenu: () => ipcRenderer.send("aegis:companionContextMenu"),

  onSharedState: (cb) => {
    const handler = (_ev, state) => cb(state);
    ipcRenderer.on("aegis:sharedState", handler);
    return () => ipcRenderer.removeListener("aegis:sharedState", handler);
  },
  onCompanionEvent: (cb) => {
    const handler = (_ev, evt) => cb(evt);
    ipcRenderer.on("aegis:companionEvent", handler);
    return () => ipcRenderer.removeListener("aegis:companionEvent", handler);
  },
  onNavigateView: (cb) => {
    const handler = (_ev, view) => cb(view);
    ipcRenderer.on("aegis:navigateView", handler);
    return () => ipcRenderer.removeListener("aegis:navigateView", handler);
  },

  // Skydive Overlay & GUI Control APIs
  showOverlay: () => ipcRenderer.send("aegis:overlayShow"),
  hideOverlay: () => ipcRenderer.send("aegis:overlayHide"),
  getOverlayBounds: () => ipcRenderer.invoke("aegis:overlayGetBounds"),
  setGuiControlActive: (active) => ipcRenderer.send("aegis:setGuiControlActive", Boolean(active)),
  abortDesktopAgent: (reason) => ipcRenderer.invoke("aegis:abortDesktopAgent", reason || "ui_stop"),
  onOverlayBounds: (cb) => {
    const handler = (_ev, bounds) => cb(bounds);
    ipcRenderer.on("aegis:overlayBounds", handler);
    return () => ipcRenderer.removeListener("aegis:overlayBounds", handler);
  },
  onOverlayEvent: (cb) => {
    const handler = (_ev, evt) => cb(evt);
    ipcRenderer.on("aegis:overlayEvent", handler);
    return () => ipcRenderer.removeListener("aegis:overlayEvent", handler);
  },
});

window.addEventListener("DOMContentLoaded", () => {
  document.documentElement.classList.add("aegis-native-app");
});
