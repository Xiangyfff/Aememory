import { BrowserWindow, dialog, ipcMain, shell, type WebContents } from "electron";
import type { EngineProcess } from "../engine-process";
import { isAllowedKnowledgeSource } from "../knowledge-links";

export function registerSettingsIpc(contents: WebContents, engineProcess: EngineProcess, sessionIdPattern: RegExp) {
  const engineRequest = engineProcess.request;
  ipcMain.handle("engine:status", () => engineProcess.status);
  ipcMain.handle("rag-memory:list", async (event) => {
    if (event.senderFrame !== contents.mainFrame) throw new Error("无效的记忆请求。");
    const response = await engineRequest("/api/v1/rag/memories", "GET", 5000);
    if (!response.ok) throw new Error("读取记忆失败。");
    return response.json();
  });
  ipcMain.handle("rag-memory:clear", async event => {
    const owner = BrowserWindow.fromWebContents(contents);
    if (!owner || event.senderFrame !== contents.mainFrame) throw new Error("无效的记忆请求。");
    const choice = await dialog.showMessageBox(owner, {
      type: "warning", message: "清空个人记忆？",
      detail: "将结束当前对话，永久删除本机的全部对话记录、经历和个人记忆。游戏知识库和应用设置会保留。",
      buttons: ["取消", "确认清空"], defaultId: 0, cancelId: 0,
    });
    if (choice.response !== 1) return false;
    const response = await engineRequest("/api/v1/rag/memories", "DELETE", 15000);
    if (!response.ok) throw new Error("清空失败。");
    return true;
  });
  ipcMain.handle("rag-memory:forget", async (event, memoryId: string) => {
    if (event.senderFrame !== contents.mainFrame) throw new Error("无效的记忆请求。");
    if (typeof memoryId !== "string" || !/^m-[0-9a-f]{8,}$/.test(memoryId)) throw new Error("无效的记忆编号。");
    const response = await engineRequest(`/api/v1/rag/memories/${memoryId}`, "DELETE", 5000);
    if (!response.ok) throw new Error("忘记失败。");
    return response.json();
  });
  ipcMain.handle("rag-history:list", async (event) => {
    if (event.senderFrame !== contents.mainFrame) throw new Error("无效的回顾请求。");
    const response = await engineRequest("/api/v1/rag/history", "GET", 5000);
    if (!response.ok) throw new Error("读取回顾失败。");
    return response.json();
  });
  ipcMain.handle("knowledge:open-source", (event, url: unknown) => {
    if (event.senderFrame !== contents.mainFrame || !isAllowedKnowledgeSource(url)) {
      throw new Error("无效的资料来源。");
    }
    return shell.openExternal(url);
  });
}
