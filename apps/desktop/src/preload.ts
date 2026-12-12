import { contextBridge, ipcRenderer } from "electron";
import type { CompanionBridge } from "./transport/protocol";

const bridge: CompanionBridge = {
  ragMemories: () => ipcRenderer.invoke("rag-memory:list"),
  clearRagMemories: () => ipcRenderer.invoke("rag-memory:clear"),
  forgetRagMemory: (memoryId) => ipcRenderer.invoke("rag-memory:forget", memoryId),
  ragHistory: () => ipcRenderer.invoke("rag-history:list"),
  openKnowledgeSource: (url) => ipcRenderer.invoke("knowledge:open-source", url),
  getEngineStatus: () => ipcRenderer.invoke("engine:status"),
  restartEngine: () => ipcRenderer.invoke("engine:restart"),
  setCaptureEnabled: (enabled) => ipcRenderer.invoke("privacy:enabled", enabled),
  publishCaption: (event, text) => ipcRenderer.send("avatar:caption", event, text),
  publishAvatarState: state => ipcRenderer.send("avatar:state", state),
  onAvatarSpeaking: listener => {
    const receive = (_event: Electron.IpcRendererEvent, speaking: boolean) => listener(speaking);
    ipcRenderer.on("avatar:speaking", receive);
    return () => ipcRenderer.removeListener("avatar:speaking", receive);
  },
  onSettingsVisibility: listener => {
    const receive = (_event: Electron.IpcRendererEvent, visible: boolean) => listener(visible);
    ipcRenderer.on("settings:visibility", receive);
    return () => ipcRenderer.removeListener("settings:visibility", receive);
  },
  settingsVisible: () => ipcRenderer.invoke("settings:visibility"),
  avatarPreferences: update => ipcRenderer.invoke("avatar:preferences", update),
  onAvatarPreferences: listener => {
    const receive = (_event: Electron.IpcRendererEvent, value: Parameters<typeof listener>[0]) => listener(value);
    ipcRenderer.on("avatar:preferences-changed", receive);
    return () => ipcRenderer.removeListener("avatar:preferences-changed", receive);
  },
  onCapturePauseRequested: (listener) => {
    const receive = () => listener();
    ipcRenderer.on("privacy:pause-requested", receive);
    return () => ipcRenderer.removeListener("privacy:pause-requested", receive);
  },
  onCaptureResumeRequested: (listener) => {
    const receive = () => listener();
    ipcRenderer.on("privacy:resume-requested", receive);
    return () => ipcRenderer.removeListener("privacy:resume-requested", receive);
  },
  showCaptureSetup: () => ipcRenderer.send("privacy:show-setup"),
  publishVoiceStatus: status => ipcRenderer.send("avatar:voice-status", status),
  setCaptureGrant: (kind, enabled) => ipcRenderer.invoke("privacy:grant", kind, enabled),
  captureFailure: () => ipcRenderer.invoke("capture:failure"),
  startConversation: (voice) => ipcRenderer.invoke("conversation:start", voice),
  closeConversation: (sessionId) => ipcRenderer.invoke("conversation:close", sessionId),
  cancelTurn: (sessionId, turnId) => ipcRenderer.invoke("turn:cancel", sessionId, turnId),
  openRealtime: (sessionId) => ipcRenderer.invoke("realtime:open", sessionId),
  closeRealtime: (sessionId) => ipcRenderer.invoke("realtime:close", sessionId),
  onRealtimeClosed: (listener) => {
    const receive = () => listener();
    ipcRenderer.on("realtime:closed", receive);
    return () => ipcRenderer.removeListener("realtime:closed", receive);
  },
  onRealtimeTranscript: (listener) => {
    const receive = (_event: Electron.IpcRendererEvent, transcript: Parameters<typeof listener>[0]) => listener(transcript);
    ipcRenderer.on("realtime:transcript", receive);
    return () => ipcRenderer.removeListener("realtime:transcript", receive);
  },
  onRealtimeReply: (listener) => {
    const receive = (_event: Electron.IpcRendererEvent, reply: Parameters<typeof listener>[0]) => listener(reply);
    ipcRenderer.on("realtime:reply", receive);
    return () => ipcRenderer.removeListener("realtime:reply", receive);
  },
  startRealtimeTurn: (sessionId, turnId, fault, gameContext) =>
    ipcRenderer.send("realtime:start", sessionId, turnId, fault, gameContext),
  sendRealtimeAudio: (sessionId, turnId, frames) => ipcRenderer.send("realtime:audio", sessionId, turnId, frames),
  cancelRealtimeTurn: (sessionId, turnId) => ipcRenderer.send("realtime:cancel", sessionId, turnId),
  finishRealtimeTurn: (sessionId, turnId, hasImage, keepFrames, world) =>
    ipcRenderer.invoke("realtime:finish", sessionId, turnId, hasImage, keepFrames, world),
  sendRealtimeImage: (sessionId, turnId, image) => ipcRenderer.send("realtime:image", sessionId, turnId, image),
  speakRealtimeTurn: (sessionId, turnId, fault) => ipcRenderer.invoke("realtime:speak", sessionId, turnId, fault),
  speakProactive: (sessionId, turnId, trigger) => ipcRenderer.invoke("realtime:proactive", sessionId, turnId, trigger),
  confirmProactivePlayback: (sessionId, turnId) => ipcRenderer.send("realtime:proactive-played", sessionId, turnId),
  faultSimulationEnabled: () => ipcRenderer.invoke("diagnostics:fault-enabled"),
  recordMetric: (turnId, metric) => ipcRenderer.send("diagnostics:record", turnId, metric),
  onCaptureLost: (listener) => {
    const receive = () => listener();
    ipcRenderer.on("capture:lost", receive);
    return () => ipcRenderer.removeListener("capture:lost", receive);
  },
  onCapturedGameFocus: (listener) => {
    const receive = (_event: Electron.IpcRendererEvent, focused: boolean) => listener(focused);
    ipcRenderer.on("capture:focus", receive);
    return () => ipcRenderer.removeListener("capture:focus", receive);
  },
  recognizeScene: (sessionId, regions, inventoryFilter) => ipcRenderer.invoke("scene:recognize", sessionId, regions, inventoryFilter),
  cancelSceneRecognition: (sessionId) => ipcRenderer.send("scene:cancel", sessionId),
};
contextBridge.exposeInMainWorld("companion", bridge);
