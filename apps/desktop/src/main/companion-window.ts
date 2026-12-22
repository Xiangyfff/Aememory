import { app, BrowserWindow, ipcMain, Menu, screen } from "electron";
import { readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import type { AvatarPreferences, VoiceStartupStatus } from "../transport/protocol";

const size = 96;
const captionWidth = 280;
const voiceLabels: Record<VoiceStartupStatus, string> = {
  consent: "等待授权", paused: "陪伴已暂停", starting: "正在启动陪伴",
  listening: "麦克风正在监听", attention: "陪伴连接失败，请检查设置", idle: "陪伴未开启",
};
type Point = { x: number; y: number };

function fit(point: Point) {
  const area = screen.getDisplayNearestPoint(point).workArea;
  return {
    x: Math.max(area.x, Math.min(point.x, area.x + area.width - size)),
    y: Math.max(area.y, Math.min(point.y, area.y + area.height - size)),
  };
}

export async function showCompanionWindow(settings: BrowserWindow, pause: () => void) {
  const path = join(app.getPath("userData"), "avatar-position.json");
  const preferencesPath = join(app.getPath("userData"), "avatar-preferences.json");
  let preferences: AvatarPreferences = { subtitles: true, muted: false, volume: 100, opacity: 100, motion: true };
  function validated(update: unknown) {
    const next = { ...preferences };
    if (!update || typeof update !== "object") return next;
    const value = update as Partial<AvatarPreferences>;
    for (const key of ["subtitles", "muted", "motion"] as const) {
      if (typeof value[key] === "boolean") next[key] = value[key];
    }
    for (const key of ["volume", "opacity"] as const) {
      const number = value[key];
      if (typeof number === "number" && Number.isFinite(number)) {
        next[key] = Math.min(100, Math.max(key === "opacity" ? 30 : 0, Math.round(number)));
      }
    }
    return next;
  }
  try { preferences = validated(JSON.parse(readFileSync(preferencesPath, "utf8"))); } catch { /* Use defaults. */ }
  const primary = screen.getPrimaryDisplay().workArea;
  let position = { x: primary.x + 12, y: primary.y + Math.round((primary.height - size) * 0.65) };
  try {
    const saved = JSON.parse(readFileSync(path, "utf8"));
    if (Number.isSafeInteger(saved?.x) && Number.isSafeInteger(saved?.y)) position = saved;
  } catch { /* Use the default location. */ }
  const avatar = new BrowserWindow({
    ...fit(position), width: size, height: size, show: false, transparent: true, frame: false,
    alwaysOnTop: true, resizable: false, skipTaskbar: true, focusable: false, hasShadow: false,
    webPreferences: { preload: join(__dirname, "avatar-preload.cjs"), sandbox: true, contextIsolation: true },
  });
  avatar.setAlwaysOnTop(true, "screen-saver");
  avatar.on("show", () => avatar.setAlwaysOnTop(true, "screen-saver"));
  avatar.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
  avatar.webContents.on("will-navigate", event => event.preventDefault());
  let ignoring = true;
  avatar.setIgnoreMouseEvents(true);
  let drag: { cursor: Point; window: Point; moved: boolean } | undefined;
  let anchor = fit(position);
  let text = "";
  let onLeft = false;
  let bubbleWidth = 0;
  let hideAt = Infinity;
  let fading = false;
  let voiceStatus: VoiceStartupStatus = "starting";
  const showSettings = () => { settings.show(); settings.focus(); };
  function layout() {
    anchor = fit(anchor);
    const area = screen.getDisplayNearestPoint({ x: anchor.x + size / 2, y: anchor.y }).workArea;
    const left = anchor.x - area.x;
    const right = area.x + area.width - anchor.x - size;
    onLeft = right < captionWidth && left > right;
    bubbleWidth = preferences.subtitles && text ? Math.max(0, Math.min(captionWidth, onLeft ? left : right)) : 0;
    if (bubbleWidth < 80) bubbleWidth = 0;
    avatar.setBounds({ x: anchor.x - (onLeft ? bubbleWidth : 0), y: anchor.y,
      width: size + bubbleWidth, height: size });
    avatar.webContents.send("avatar:subtitle", bubbleWidth ? text : "", onLeft, fading);
  }
  function broadcastPreferences() {
    if (!settings.isDestroyed()) settings.webContents.send("avatar:preferences-changed", preferences);
    avatar.webContents.send("avatar:appearance", preferences.opacity, preferences.motion);
  }
  function updatePreferences(update: unknown) {
    preferences = validated(update);
    try { writeFileSync(preferencesPath, JSON.stringify(preferences)); } catch (error) {
      console.error("Could not save avatar preferences:", error);
    }
    broadcastPreferences();
    layout();
    return preferences;
  }
  function updateHitTest() {
    const cursor = screen.getCursorScreenPoint();
    const bubbleX = onLeft ? anchor.x - bubbleWidth : anchor.x + size;
    const hovering = bubbleWidth > 0 && cursor.x >= bubbleX && cursor.x < bubbleX + bubbleWidth &&
      cursor.y >= anchor.y + 14 && cursor.y < anchor.y + 82;
    if (Date.now() >= hideAt && text) {
      if (hovering) {
        hideAt = Date.now() + 900;
        if (fading) {
          fading = false;
          layout();
        }
      } else if (!fading) {
        fading = true;
        hideAt = Date.now() + 250;
        layout();
      }
      else {
        text = "";
        fading = false;
        hideAt = Infinity;
        layout();
      }
    }
    const next = !drag && !hovering &&
      Math.hypot(cursor.x - anchor.x - size / 2, cursor.y - anchor.y - size / 2) >= 38;
    if (next === ignoring) return;
    ignoring = next;
    avatar.setIgnoreMouseEvents(next);
  }
  const timer = setInterval(updateHitTest, 40);
  const reposition = () => layout();
  screen.on("display-removed", reposition);
  screen.on("display-metrics-changed", reposition);
  const action = (event: Electron.IpcMainEvent, value: unknown) => {
    if (event.senderFrame !== avatar.webContents.mainFrame) return;
    if (value === "begin") drag = { cursor: screen.getCursorScreenPoint(), window: anchor, moved: false };
    if (value === "move" && drag) {
      const cursor = screen.getCursorScreenPoint();
      const point = fit({ x: drag.window.x + cursor.x - drag.cursor.x, y: drag.window.y + cursor.y - drag.cursor.y });
      anchor = point;
      layout();
      drag.moved = true;
    }
    if (value === "end") {
      if (drag?.moved) {
        const { x, y } = anchor;
        try { writeFileSync(path, JSON.stringify({ x, y })); } catch { /* Preferences are optional. */ }
      }
      drag = undefined;
      updateHitTest();
    }
    if (value === "menu") Menu.buildFromTemplate([
      { label: voiceLabels[voiceStatus], enabled: false },
      { label: "设置", click: showSettings },
      { label: "显示字幕", type: "checkbox", checked: preferences.subtitles,
        click: item => updatePreferences({ subtitles: item.checked }) },
      { label: "播报静音", type: "checkbox", checked: preferences.muted,
        click: item => updatePreferences({ muted: item.checked }) },
      voiceStatus === "consent" ? { label: "设置采集授权", click: showSettings }
        : voiceStatus === "paused" ? { label: "恢复陪伴", click: () => settings.webContents.send("privacy:resume-requested") }
        : { label: "暂停交互", click: pause },
      { label: "退出程序", click: () => app.quit() },
    ]).popup({ window: avatar });
  };
  const caption = (event: Electron.IpcMainEvent, kind: unknown, value: unknown) => {
    if (settings.isDestroyed() || event.senderFrame !== settings.webContents.mainFrame) return;
    if (kind === "show" && typeof value === "string" && value.length <= 1600) {
      text = value;
      fading = false;
      hideAt = Infinity;
    } else if (kind === "finish") {
      hideAt = Date.now() + 1800;
      return;
    } else if (kind === "clear") {
      text = "";
      fading = false;
      hideAt = Infinity;
    } else return;
    layout();
  };
  ipcMain.on("avatar:action", action);
  ipcMain.on("avatar:caption", caption);
  let speaking = false;
  const visualState = (event: Electron.IpcMainEvent, state: unknown) => {
    if (settings.isDestroyed() || event.senderFrame !== settings.webContents.mainFrame) return;
    if (state === "idle" || state === "listening" || state === "thinking" || state === "interrupted" ||
        state === "error" || state === "mouth-open" || state === "mouth-closed") {
      avatar.webContents.send("avatar:visual-state", state);
      const isSpeaking = state === "mouth-open" || state === "mouth-closed";
      if (isSpeaking !== speaking) {
        speaking = isSpeaking;
        settings.webContents.send("avatar:speaking", speaking);
      }
    }
  };
  ipcMain.on("avatar:state", visualState);
  const showSetup = (event: Electron.IpcMainEvent) => {
    if (!settings.isDestroyed() && event.senderFrame === settings.webContents.mainFrame) showSettings();
  };
  const receiveVoiceStatus = (event: Electron.IpcMainEvent, status: unknown) => {
    if (settings.isDestroyed() || event.senderFrame !== settings.webContents.mainFrame ||
        typeof status !== "string" || !Object.prototype.hasOwnProperty.call(voiceLabels, status)) return;
    voiceStatus = status as VoiceStartupStatus;
    avatar.webContents.send("avatar:voice-status", voiceStatus, voiceLabels[voiceStatus]);
  };
  ipcMain.on("privacy:show-setup", showSetup);
  ipcMain.on("avatar:voice-status", receiveVoiceStatus);
  ipcMain.handle("avatar:preferences", (event, update: unknown) => {
    if (settings.isDestroyed() || event.senderFrame !== settings.webContents.mainFrame) throw new Error("Invalid settings sender");
    return update === undefined ? preferences : updatePreferences(update);
  });
  avatar.once("closed", () => {
    clearInterval(timer);
    screen.removeListener("display-removed", reposition);
    screen.removeListener("display-metrics-changed", reposition);
    ipcMain.removeListener("avatar:action", action);
    ipcMain.removeListener("avatar:caption", caption);
    ipcMain.removeListener("avatar:state", visualState);
    ipcMain.removeListener("privacy:show-setup", showSetup);
    ipcMain.removeListener("avatar:voice-status", receiveVoiceStatus);
    ipcMain.removeHandler("avatar:preferences");
  });
  try {
    await avatar.loadFile(join(__dirname, "avatar.html"));
    broadcastPreferences();
    avatar.showInactive();
  } catch (error) {
    avatar.destroy();
    throw error;
  }
}
