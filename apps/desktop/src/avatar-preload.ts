import { contextBridge, ipcRenderer } from "electron";

contextBridge.exposeInMainWorld("avatar", {
  onVoiceStatus: (listener: (status: string, label: string) => void) => {
    ipcRenderer.on("avatar:voice-status", (_event, status: string, label: string) => listener(status, label));
  },
  onAppearance: (listener: (opacity: number, motion: boolean) => void) => {
    ipcRenderer.on("avatar:appearance", (_event, opacity: number, motion: boolean) => listener(opacity, motion));
  },
  action: (action: "begin" | "move" | "end" | "menu") => ipcRenderer.send("avatar:action", action),
  onVisualState: (listener: (state: string) => void) => {
    ipcRenderer.on("avatar:visual-state", (_event, state: string) => listener(state));
  },
  onSubtitle: (listener: (text: string, onLeft: boolean, fading: boolean) => void) => {
    ipcRenderer.on("avatar:subtitle", (_event, text: string, onLeft: boolean, fading: boolean) =>
      listener(text, onLeft, fading));
  },
});
