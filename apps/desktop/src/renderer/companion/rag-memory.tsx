import { useEffect, useState } from "react";
import type { EngineStatus, RagMemory } from "../../transport/protocol";

const kinds: Record<string, string> = {
  preference: "偏好",
  identity: "设定",
  experience: "经历",
  fact: "事实",
  procedural: "打法",
  habit: "习惯",
};

export function RagMemoryPanel({ status, onCleared }: { status: EngineStatus; onCleared(): void }) {
  const [items, setItems] = useState<RagMemory[]>([]);
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState("");

  useEffect(() => {
    if (busy) return;
    if (status !== "ready") {
      setItems([]);
      return;
    }
    let active = true;
    const load = () => {
      void window.companion.ragMemories().then(state => {
        if (active) setItems(state.items);
      }).catch(() => {
        if (active) setMessage("暂时读取不到本机记忆。");
      });
    };
    load();
    const timer = window.setInterval(load, 20000);
    const onFocus = () => load();
    window.addEventListener("focus", onFocus);
    return () => {
      active = false;
      window.clearInterval(timer);
      window.removeEventListener("focus", onFocus);
    };
  }, [status, busy]);

  async function clearAll() {
    setBusy("clear");
    setMessage("");
    try {
      if (await window.companion.clearRagMemories()) {
        setItems([]);
        setMessage("已清空个人记忆和对话记录。");
        onCleared();
      }
    } catch {
      setMessage("清空失败，请稍后重试。");
    } finally {
      setBusy("");
    }
  }

  async function forget(memoryId: string) {
    setBusy(memoryId);
    setMessage("");
    try {
      await window.companion.forgetRagMemory(memoryId);
      setItems(previous => previous.filter(item => item.memory_id !== memoryId));
      setMessage("已忘记这一条。");
    } catch {
      setMessage("忘记失败，请稍后重试。");
    } finally {
      setBusy("");
    }
  }

  return (
    <section aria-labelledby="rag-memory-heading">
      <div className="memory-heading">
        <h2 id="rag-memory-heading">我记住的</h2>
        <button type="button" className="clear-memory" disabled={!!busy || status !== "ready"}
          onClick={() => void clearAll()}>
          {busy === "clear" ? "等待清空…" : "清空个人记忆"}
        </button>
      </div>
      <p>对话里自动提炼的偏好与经历，只存在这台电脑。删除后不再出现在回答里。</p>
      {items.length === 0 ? <p>还没有自动记住的内容。</p> : (
        <ul>
          {items.map(item => (
            <li key={item.memory_id}>
              {kinds[item.kind] ?? "记忆"} · {item.subject}：{item.content}
              {item.status === "archived" && <span style={{ opacity: 0.5 }}>（已归档）</span>}
              {item.events.length > 0 && <span>（{item.events[0].summary}）</span>}{" "}
              <button type="button" disabled={!!busy} onClick={() => void forget(item.memory_id)}>
                {busy === item.memory_id ? "忘记中…" : "忘记"}
              </button>
            </li>
          ))}
        </ul>
      )}
      {message && <p role="status">{message}</p>}
    </section>
  );
}
