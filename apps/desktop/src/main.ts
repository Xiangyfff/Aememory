import { createEngineProcess } from "./main/engine-process";
import { registerSettingsIpc } from "./main/ipc/settings";
import { join, resolve } from "node:path";
import { app, BrowserWindow, ipcMain } from "electron";
import type { DiagnosticMetric } from "./transport/protocol";
import { conversations } from "./main/conversation-state";
import { registerCaptureAccess } from "./main/capture-access";
import { registerConversationIpc } from "./main/ipc/conversation";
import { desktopErrors, desktopStages, recordMetric } from "./main/diagnostics";
import { showCompanionWindow } from "./main/companion-window";

app.setName("Aemeory · 星忆");
const root = () => resolve(app.getAppPath(), "../..");
const sessionIdPattern = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;
const faultEnabled = !app.isPackaged && process.env.COMPANION_ENABLE_FAULTS === "1";
const engineProcess = createEngineProcess(root, () => app.getPath("userData"), () => {
  conversations.abort();
});

let settingsWindow: BrowserWindow | null = null;
if (app.requestSingleInstanceLock()) startDesktop();
else app.quit();

function startDesktop() {
  app.on("second-instance", () => {
    if (!settingsWindow || settingsWindow.isDestroyed()) return;
    if (settingsWindow.isMinimized()) settingsWindow.restore();
    settingsWindow.show();
    settingsWindow.focus();
    for (const other of BrowserWindow.getAllWindows()) {
      if (other !== settingsWindow && !other.isDestroyed()) other.showInactive();
    }
  });
  app.whenReady().then(createWindow).catch((error) => {
    if (engineProcess.quitting) return;
    engineProcess.fail();
    console.error("Companion startup failed:", error);
  });
}

async function createWindow() {
  const window = new BrowserWindow({
    show: false,
    width: 1040,
    height: 740,
    minWidth: 460,
    minHeight: 480,
    backgroundColor: "#fff8fb",
    autoHideMenuBar: true,
    webPreferences: {
      preload: join(__dirname, "preload.cjs"),
      sandbox: true,
      contextIsolation: true,
      nodeIntegration: false,
      backgroundThrottling: false,
      autoplayPolicy: "no-user-gesture-required",
    },
  });
  settingsWindow = window;
  window.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
  window.webContents.on("will-navigate", (event) => event.preventDefault());
  const contents = window.webContents;
  const notifyVisibility = () => {
    if (!contents.isDestroyed()) contents.send("settings:visibility", window.isVisible() && !window.isMinimized());
  };
  window.on("show", notifyVisibility);
  window.on("hide", notifyVisibility);
  window.on("minimize", notifyVisibility);
  window.on("restore", notifyVisibility);
  ipcMain.handle("settings:visibility", event =>
    event.senderFrame === contents.mainFrame && window.isVisible() && !window.isMinimized());
  registerSettingsIpc(contents, engineProcess, sessionIdPattern);
  const capture = registerCaptureAccess(window, engineProcess, conversations);
  ipcMain.handle("diagnostics:fault-enabled", (event) => event.senderFrame === contents.mainFrame && faultEnabled);
  ipcMain.on("diagnostics:record", (event, turnId: string, metric: DiagnosticMetric) => {
    if (event.senderFrame !== contents.mainFrame || typeof turnId !== "string" || !sessionIdPattern.test(turnId) ||
        !metric || !desktopStages.has(metric.stage) || !Number.isFinite(metric.ms) || metric.ms < 0 ||
        (metric.error !== undefined && !desktopErrors.has(metric.error))) return;
    recordMetric(turnId, metric);
  });
  ipcMain.handle("engine:restart", async (event) => {
    if (event.senderFrame !== contents.mainFrame) throw new Error("Invalid restart request");
    await engineProcess.restart();
  });
  registerConversationIpc(window, engineProcess, conversations, capture, sessionIdPattern, faultEnabled);
  try {
    await showCompanionWindow(window, () => contents.send("privacy:pause-requested"));
    window.on("close", event => {
      if (!engineProcess.quitting) {
        event.preventDefault();
        window.hide();
      }
    });
  } catch (error) {
    console.error("Avatar startup failed:", error);
    window.show();
  }
  await window.loadFile(join(__dirname, "index.html"));
  await engineProcess.launchEngine();
}

app.on("window-all-closed", () => app.quit());
app.on("before-quit", (event) => {
  if (engineProcess.quitting) return;
  const exited = engineProcess.stop();
  if (exited) {
    event.preventDefault();
    void exited.then(() => app.quit());
  }
});
