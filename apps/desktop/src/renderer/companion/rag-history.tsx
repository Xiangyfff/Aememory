import { useEffect, useState } from "react";
import type { EngineStatus, RagHistory } from "../../transport/protocol";

const roles: Record<string, string> = { user: "你", assistant: "她" };

function clock(value: string): string {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  return `${String(date.getHours()).padStart(2, "0")}:${String(date.getMinutes()).padStart(2, "0")}`;
}

export function RagHistoryPanel({ status }: { status: EngineStatus }) {
  const [open, setOpen] = useState(false);
  const [history, setHistory] = useState<RagHistory | null>(null);
  const [message, setMessage] = useState("");

  useEffect(() => {
    if (!open || status !== "ready") return;
    let active = true;
    const load = () => {
      void window.companion.ragHistory().then(next => {
        if (active) setHistory(next);
      }).catch(() => {
        if (active) setMessage("暂时读取不到回顾。");
      });
    };
    load();
    const timer = window.setInterval(load, 20000);
    return () => {
      active = false;
      window.clearInterval(timer);
    };
  }, [open, status]);

  return (
    <section aria-labelledby="rag-history-heading">
      <details open={open} onToggle={event => setOpen(event.currentTarget.open)}>
        <summary id="rag-history-heading">回顾</summary>
        {status !== "ready" && <p>引擎就绪后可用。</p>}
        {status === "ready" && !history && !message && <p>正在读取…</p>}
        {history && history.turns.length === 0 && <p>还没有对话记录。</p>}
        {history && history.turns.length > 0 && (
          <>
            <h3>最近的对话</h3>
            <ul>
              {history.turns.slice(-20).map((turn, index) => (
                <li key={`${turn.ts}-${index}`}>
                  <span style={{ opacity: 0.6 }}>{clock(turn.ts)}</span>{" "}
                  <strong>{roles[turn.role] ?? turn.role}</strong>：{turn.content}
                </li>
              ))}
            </ul>
          </>
        )}
        {history && history.events.length > 0 && (
          <>
            <h3>经历过的事</h3>
            <ul>
              {history.events.map(event => (
                <li key={event.event_id}>
                  <strong>{event.title}</strong>
                  {event.event_time ? ` · ${event.event_time.slice(0, 10)}` : ""}：{event.summary}
                  {event.status === "archived" && <span style={{ opacity: 0.5 }}>（已归档）</span>}
                </li>
              ))}
            </ul>
          </>
        )}
        {message && <p role="status">{message}</p>}
      </details>
    </section>
  );
}
