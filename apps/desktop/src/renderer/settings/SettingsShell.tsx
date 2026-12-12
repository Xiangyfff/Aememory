import { useState, type ReactNode } from "react";
import type { EngineStatus } from "../../transport/protocol";

const pages = {
  avatar: "桌宠",
  voice: "语音与游戏",
  memory: "记忆与回顾",
  privacy: "隐私与数据",
} as const;
type Page = keyof typeof pages;

const engineLabel: Record<EngineStatus, string> = {
  starting: "引擎启动中",
  ready: "本地引擎就绪",
  failed: "本地引擎已停止",
};

export function SettingsShell({ firstUse, engine, restart, panels }: {
  firstUse: boolean;
  engine: EngineStatus;
  restart(): void;
  panels: Record<Page, ReactNode>;
}) {
  const [page, setPage] = useState<Page>(firstUse ? "privacy" : "avatar");

  return (
    <div className="settings-shell">
      <aside className="settings-rail">
        <div className="settings-brand"><span aria-hidden="true">✦</span>游戏伴侣</div>
        <nav aria-label="设置页面">
          {Object.entries(pages).map(([id, title]) => (
            <button key={id} type="button" aria-current={id === page ? "page" : undefined}
              aria-controls={`settings-${id}`} onClick={() => setPage(id as Page)}>
              {title}
            </button>
          ))}
        </nav>
        <div className="engine-status" data-engine={engine}>
          <span role="status">{engineLabel[engine]}</span>
          {engine === "failed" && <button type="button" onClick={restart}>重启引擎</button>}
        </div>
      </aside>
      <main className="settings-main">
        <header className="settings-header"><h1>{pages[page]}</h1></header>
        {Object.keys(pages).map(id => (
          <div id={`settings-${id}`} key={id} hidden={id !== page} className="settings-page">
            {panels[id as Page]}
          </div>
        ))}
      </main>
    </div>
  );
}
