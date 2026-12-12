import { desktopCapturer, ipcMain, type BrowserWindow } from "electron";
import { CapturePolicy } from "./capture-policy";
import { randomUUID } from "node:crypto";
import { recordMetric } from "./diagnostics";
import { findGameWindows, monitorFocus } from "./hotkey";
import { maxTitleRegionBytes, recognizeScene, titleRegionCount } from "./scene-ocr";
import type { CaptureFailure, SceneRecognition } from "../transport/protocol";
import type { EngineProcess } from "./engine-process";
import type { conversations as conversationStore } from "./conversation-state";

export function registerCaptureAccess(window: BrowserWindow, engineProcess: EngineProcess,
                                      conversations: typeof conversationStore) {
  const contents = window.webContents;
  let failure: CaptureFailure | undefined;
  const privacy = new CapturePolicy();
  let capturedGameHandle: string | undefined;
  let focusedGameHandle: string | undefined;
  let captureFocused = false;
  let sceneJob: AbortController | undefined;
  let stopFocusMonitor: (() => void) | undefined;

  function cancelSceneRecognition() {
    sceneJob?.abort();
    sceneJob = undefined;
  }

  function notifyCaptureFocus() {
    const focused = capturedGameHandle !== undefined && capturedGameHandle === focusedGameHandle &&
      privacy.canCapture("game");
    if (focused === captureFocused) return;
    captureFocused = focused;
    if (!focused) cancelSceneRecognition();
    if (!contents.isDestroyed()) contents.send("capture:focus", focused);
  }

  function clearGameCapture() {
    stopFocusMonitor?.();
    stopFocusMonitor = undefined;
    capturedGameHandle = undefined;
    focusedGameHandle = undefined;
    cancelSceneRecognition();
    notifyCaptureFocus();
  }

  async function closeCaptureConversation() {
    clearGameCapture();
    conversations.abort();
  }

  async function pauseCapture() {
    privacy.pause();
    await closeCaptureConversation();
  }

  ipcMain.handle("privacy:enabled", async (event, enabled: unknown) => {
    if (event.senderFrame !== contents.mainFrame || typeof enabled !== "boolean") {
      throw new Error("Invalid capture setting");
    }
    if (enabled) {
      privacy.resume();
    } else {
      await pauseCapture();
    }
  });
  ipcMain.handle("privacy:grant", async (event, kind: unknown, enabled: unknown) => {
    if (event.senderFrame !== contents.mainFrame || (kind !== "microphone" && kind !== "game") ||
        typeof enabled !== "boolean") throw new Error("Invalid capture grant");
    privacy.setGrant(kind, enabled);
    if (kind === "game" && enabled) failure = undefined;
    if (!enabled) {
      if (kind === "game" && conversations.voice?.voice) {
        const connection = conversations.voice.realtime;
        try { connection?.cancelGameTurn(); } catch { connection?.drop(); }
        clearGameCapture();
        return;
      }
      await closeCaptureConversation();
    }
  });
  ipcMain.handle("capture:failure", event => event.senderFrame === contents.mainFrame ? failure : undefined);
  contents.session.setDisplayMediaRequestHandler(async (request, callback) => {
    // Electron accepts null to deny capture, though its v42 types omit it.
    const respond = callback as (streams: Electron.Streams | null) => void;
    const id = randomUUID();
    const started = performance.now();
    const revision = privacy.revision;
    const current = () => !contents.isDestroyed() && privacy.canCapture("game") && revision === privacy.revision;
    const deny = (reason: CaptureFailure) => {
      if (revision === privacy.revision) failure = reason;
      recordMetric(id, { stage: "capture_window", ms: Math.round(performance.now() - started), error: reason });
      respond(null);
    };
    if (!current() || request.frame !== contents.mainFrame || request.audioRequested) return deny("permission");
    failure = undefined;
    let source: Electron.DesktopCapturerSource | undefined;
    let handle: string | undefined;
    try {
      for (let attempt = 0; attempt < 2; attempt++) {
        if (attempt) await new Promise(resolve => setTimeout(resolve, 350));
        if (!current()) return deny("permission");
        const [windows, handles] = await Promise.all([
          desktopCapturer.getSources({ types: ["window"], thumbnailSize: { width: 0, height: 0 } }),
          findGameWindows(engineProcess.python()),
        ]);
        if (!current()) return deny("permission");
        if (handles.size > 1) return deny("multiple");
        handle = handles.values().next().value;
        source = handle ? windows.find(item => item.id.split(":")[0] === "window" &&
          item.id.split(":")[1] === handle) : undefined;
        if (source) break;
      }
    } catch {
      return deny("enumeration");
    }
    if (!source || !handle) return deny(handle ? "unavailable" : "missing");
    clearGameCapture();
    capturedGameHandle = handle;
    stopFocusMonitor = monitorFocus(engineProcess.python(), handle, active => {
      if (active === null) {
        clearGameCapture();
        failure = "focus";
        recordMetric(id, { stage: "capture_focus", ms: Math.round(performance.now() - started), error: failure });
        if (!contents.isDestroyed()) contents.send("capture:lost");
        return;
      }
      focusedGameHandle = active ? handle : undefined;
      notifyCaptureFocus();
    });
    recordMetric(id, { stage: "capture_window", ms: Math.round(performance.now() - started) });
    respond({ video: source });
  });

  ipcMain.on("scene:cancel", (event, sessionId: unknown) => {
    if (event.senderFrame === contents.mainFrame && conversations.find(sessionId)) cancelSceneRecognition();
  });
  ipcMain.handle("scene:recognize", async (event, sessionId: unknown, regions: unknown, inventoryFilter: unknown): Promise<SceneRecognition> => {
    if (event.senderFrame !== contents.mainFrame || !captureFocused || !privacy.canCapture("game") ||
        !conversations.voice || conversations.voice.id !== sessionId || sceneJob ||
        typeof inventoryFilter !== "boolean" || !Array.isArray(regions) || regions.length !== titleRegionCount ||
        regions.some(region => !(region instanceof ArrayBuffer) || region.byteLength < 8 ||
          region.byteLength > maxTitleRegionBytes)) {
      return { status: "failed" };
    }
    const job = new AbortController();
    sceneJob = job;
    try {
      return await recognizeScene(regions, inventoryFilter, job.signal);
    } finally {
      if (sceneJob === job) sceneJob = undefined;
    }
  });
  contents.session.setPermissionCheckHandler((sender, permission, _origin, details) =>
    sender === contents && permission === "media" && details.isMainFrame && details.mediaType !== "video" &&
    privacy.canCapture("microphone")
  );
  contents.session.setPermissionRequestHandler((sender, permission, respond, details) => {
    const media = permission === "media" ? (details as Electron.MediaAccessPermissionRequest).mediaTypes : undefined;
    // Chromium reports getDisplayMedia as a media request with no device types.
    const screenCapture = permission === "display-capture" || media?.length === 0;
    respond(sender === contents && details.isMainFrame &&
      (screenCapture ? privacy.canCapture("game") :
        media?.length === 1 && media[0] === "audio" && privacy.canCapture("microphone")));
  });
  const revokeOnNavigation = () => void pauseCapture().catch(() => {});
  contents.on("render-process-gone", revokeOnNavigation);
  contents.on("did-start-loading", revokeOnNavigation);
  window.on("closed", () => {
    clearGameCapture();
  });
  return { privacy, get focused() { return captureFocused; },
    get gameHandle() { return capturedGameHandle; } };
}

export type CaptureAccess = ReturnType<typeof registerCaptureAccess>;
