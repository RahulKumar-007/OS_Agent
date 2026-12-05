const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("aegisDesktop", {
  isNative: true,
  minimize: () => ipcRenderer.send("aegis:minimize"),
  toggleMaximize: () => ipcRenderer.send("aegis:toggleMaximize"),
  close: () => ipcRenderer.send("aegis:close"),
  startDrag: () => {}, // Handled natively by CSS -webkit-app-region: drag
  openExternal: (url) => ipcRenderer.send("aegis:openExternal", url),
  pickFolder: (title) => ipcRenderer.invoke("aegis:pickFolder", title),
  pickFile: (title) => ipcRenderer.invoke("aegis:pickFile", title),
  getAuthToken: () => ipcRenderer.invoke("aegis:getToken"),
});

window.addEventListener("DOMContentLoaded", () => {
  document.documentElement.classList.add("aegis-native-app");
});
