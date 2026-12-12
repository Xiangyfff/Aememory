import { randomUUID } from "node:crypto";
import { ipcMain, type BrowserWindow } from "electron";
import { RealtimeConnection } from "../../transport/realtime";
import { proactiveScenes, type ProactiveTrigger } from "../../transport/protocol";
import type { WorldSnapshot } from "../../renderer/vision/world-state";
import type { DesktopConversation, conversations as conversationStore } from "../conversation-state";
import type { CaptureAccess } from "../capture-access";
import type { EngineProcess } from "../engine-process";

export function registerConversationIpc(window: BrowserWindow, engineProcess: EngineProcess,
                                        conversations: typeof conversationStore, capture: CaptureAccess,
                                        sessionIdPattern: RegExp, faultEnabled: boolean) {
  const contents = window.webContents;
  const { privacy } = capture;
  ipcMain.handle("conversation:start", (event, voice: unknown = false) => {
    if (event.senderFrame !== contents.mainFrame || !privacy.isEnabled() || typeof voice !== "boolean" ||
        !(voice ? privacy.canCapture("microphone") : privacy.canUpload())) throw new Error("Capture permission required");
    if (voice && conversations.voice) {
      conversations.voice.voice = true;
      return conversations.voice.id;
    }
    conversations.abort();
    const id = randomUUID();
    conversations.voice = { id, voice, controller: new AbortController() };
    return id;
  });
  ipcMain.handle("conversation:close", (event, sessionId: string) => {
    if (event.senderFrame !== contents.mainFrame || typeof sessionId !== "string" || !sessionIdPattern.test(sessionId)) {
      throw new Error("Invalid conversation request");
    }
    if (conversations.voice?.id === sessionId) conversations.abort();
  });
  function canUseRealtime(conversation: DesktopConversation) {
    return conversation === conversations.voice && privacy.canCapture("microphone") &&
      (conversation.voice || privacy.canCapture("game"));
  }
  ipcMain.handle("realtime:open", async (event, id: unknown) => {
    const conversation = conversations.find(id);
    if (event.senderFrame !== contents.mainFrame || !conversation || conversation.id !== id ||
        !canUseRealtime(conversation) || !engineProcess.endpoint) throw new Error("Realtime capture is unavailable");
    if (conversation.realtime) return conversation.realtime.ready;
    const { base, token } = engineProcess.endpoint;
    const connection = new RealtimeConnection(base, token, conversation.id, () => {
      if (conversation.realtime !== connection) return;
      conversation.realtime = undefined;
      if (!contents.isDestroyed()) contents.send("realtime:closed");
    }, (transcript) => {
      if (conversation.realtime === connection &&
          canUseRealtime(conversation) && !contents.isDestroyed()) {
        contents.send("realtime:transcript", transcript);
      }
    }, (reply) => {
      if (conversation.realtime === connection &&
          canUseRealtime(conversation) && !contents.isDestroyed()) {
        contents.send("realtime:reply", reply);
      }
    });
    conversation.realtime = connection;
    const asrAvailable = await connection.ready;
    if (!canUseRealtime(conversation) || conversation.realtime !== connection) {
      throw new Error("Realtime capture was closed");
    }
    return asrAvailable;
  });
  ipcMain.handle("realtime:close", (event, id: unknown) => {
    if (event.senderFrame === contents.mainFrame) conversations.closeRealtime(conversations.find(id));
  });
  function getRealtime(sender: Electron.WebFrameMain | null, sessionId: unknown, turnId: unknown) {
    const conversation = conversations.find(sessionId);
    if (sender !== contents.mainFrame || typeof turnId !== "string" || !sessionIdPattern.test(turnId) ||
        !conversation || conversation.id !== sessionId || !canUseRealtime(conversation)) return;
    return conversation.realtime;
  }
  ipcMain.on("realtime:start", (event, sessionId, turnId, fault, gameContext) => {
    const connection = getRealtime(event.senderFrame, sessionId, turnId);
    const selected = faultEnabled && (fault === "asr_timeout" || fault === "vision_error" || fault === "tts_error") ? fault : "";
    try {
      connection?.start(turnId, selected, gameContext === true && privacy.canUpload());
    } catch { connection?.drop(); }
  });
  ipcMain.on("realtime:audio", (event, sessionId, turnId, frames) => {
    const connection = getRealtime(event.senderFrame, sessionId, turnId);
    try { if (Array.isArray(frames)) connection?.audio(turnId, frames); } catch { connection?.drop(); }
  });
  ipcMain.on("realtime:cancel", (event, sessionId, turnId) => {
    const connection = getRealtime(event.senderFrame, sessionId, turnId);
    try { connection?.cancel(turnId); } catch { connection?.drop(); }
  });
  ipcMain.handle("realtime:finish", (event, sessionId, turnId, hasImage: unknown, keepFrames, world?: WorldSnapshot) => {
    const connection = getRealtime(event.senderFrame, sessionId, turnId);
    const allowedImage = hasImage === false ? conversations.voice?.voice : hasImage === true && privacy.canUpload();
    if (!connection || !allowedImage || typeof hasImage !== "boolean" ||
        !Number.isInteger(keepFrames) || keepFrames < 1 || keepFrames > 1500) {
      try { connection?.cancel(turnId); } catch { connection?.drop(); }
      return { warning: "实时连接或本轮媒体无效，请重新提问。" };
    }
    return connection.finish(turnId, hasImage, keepFrames, hasImage && capture.focused ? world : undefined);
  });
  ipcMain.on("realtime:image", (event, sessionId, turnId, image: unknown) => {
    const connection = getRealtime(event.senderFrame, sessionId, turnId);
    const allowed = privacy.canUpload() && image instanceof ArrayBuffer && image.byteLength >= 1 && image.byteLength <= 1_000_000;
    try { connection?.image(turnId, allowed ? image : null); } catch { connection?.drop(); }
  });
  ipcMain.handle("realtime:speak", (event, sessionId, turnId, fault) => {
    const connection = getRealtime(event.senderFrame, sessionId, turnId);
    return connection?.speak(turnId, faultEnabled && fault === "tts_error" ? fault : "") ?? { metrics: [] };
  });
  ipcMain.handle("realtime:proactive", (event, sessionId, turnId, trigger: ProactiveTrigger) => {
    const connection = getRealtime(event.senderFrame, sessionId, turnId);
    if (!connection || !trigger) return { metrics: [] };
    if (trigger.kind === "scene" && capture.focused &&
        proactiveScenes.includes(trigger.scene)) {
      return connection.proactive(turnId, { kind: "scene", scene: trigger.scene });
    }
    if (trigger.kind === "recall" && conversations.voice?.voice) {
      return connection.proactive(turnId, { kind: "recall" });
    }
    if (trigger.kind === "topic" && conversations.voice?.voice &&
        typeof trigger.id === "string" && sessionIdPattern.test(trigger.id)) {
      return connection.proactive(turnId, { kind: "topic", id: trigger.id });
    }
    return { metrics: [] };
  });
  ipcMain.on("realtime:proactive-played", (event, sessionId, turnId) => {
    const connection = getRealtime(event.senderFrame, sessionId, turnId);
    try { connection?.proactivePlayed(turnId); } catch { connection?.drop(); }
  });
  ipcMain.handle("turn:cancel", (event, sessionId: string, turnId: string) => {
    const connection = getRealtime(event.senderFrame, sessionId, turnId);
    if (!connection) throw new Error("Invalid turn cancellation");
    connection.cancel(turnId);
  });
}
