import { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { CompanionPanel } from "./renderer/companion/CompanionPanel";
import { AvatarControls } from "./renderer/avatar/AvatarControls";
import { RagHistoryPanel } from "./renderer/companion/rag-history";
import { RagMemoryPanel } from "./renderer/companion/rag-memory";
import { PrivacyControls, usePrivacy } from "./renderer/companion/privacy";
import { SettingsShell } from "./renderer/settings/SettingsShell";
import { CharacterCard } from "./renderer/settings/CharacterCard";
import type { CompanionBridge, EngineStatus, VoiceStartupStatus } from "./transport/protocol";

declare global {
  interface Window {
    companion: CompanionBridge;
  }
}

const voiceLabels: Record<VoiceStartupStatus, string> = {
  consent: "等待采集授权",
  paused: "陪伴已暂停",
  starting: "正在准备语音陪伴",
  listening: "麦克风正在监听",
  attention: "语音陪伴未就绪",
  idle: "陪伴尚未开启",
};

function App() {
  const [status, setStatus] = useState<EngineStatus>("starting");
  const privacy = usePrivacy();
  const [voice, setVoice] = useState<VoiceStartupStatus>("starting");
  const [motion, setMotion] = useState(true);
  const [memoryVersion, setMemoryVersion] = useState(0);
  const voiceStatus = !privacy.acknowledged ? "consent" : privacy.error ? "attention"
    : !privacy.enabled ? "paused" : status === "failed" ? "attention" : voice;
  useEffect(() => {
    if (!privacy.enabled) setVoice("starting");
  }, [privacy.enabled]);
  useEffect(() => {
    let active = true;
    async function refresh() {
      try {
        const next = await window.companion.getEngineStatus();
        if (active) setStatus(next);
      } catch {
        if (active) setStatus("failed");
      }
    }
    void refresh();
    const timer = window.setInterval(refresh, 500);
    return () => {
      active = false;
      window.clearInterval(timer);
    };
  }, []);

  return (
    <SettingsShell firstUse={!privacy.acknowledged} engine={status} restart={() => {
        setStatus("starting");
        void window.companion.restartEngine().catch(() => setStatus("failed"));
      }} panels={{
      avatar: <div className="avatar-overview">
        <div className="avatar-options">
          <section className="companion-summary" aria-labelledby="companion-summary-heading">
            <h2 id="companion-summary-heading">语音陪伴</h2>
            <p className="voice-label" role="status" data-voice={voiceStatus}>{voiceLabels[voiceStatus]}</p>
            {privacy.acknowledged && <button type="button" className="primary-action"
              onClick={privacy.enabled ? privacy.pause : () => void privacy.resume()}>
              {privacy.enabled ? "暂停陪伴" : "恢复陪伴"}
            </button>}
          </section>
          <AvatarControls onMotionChange={setMotion} />
        </div>
        <CharacterCard status={voiceStatus} motion={motion} />
      </div>,
      voice: privacy.enabled ? <CompanionPanel key={memoryVersion} engineStatus={status} onVoiceStatus={setVoice} />
        : <section><h2>语音与游戏</h2><p>在「隐私与数据」允许采集后，可以设置麦克风和连接游戏窗口。</p></section>,
      memory: <>
        <RagMemoryPanel status={status} onCleared={() => setMemoryVersion(version => version + 1)} />
        <RagHistoryPanel key={memoryVersion} status={status} />
      </>,
      privacy: <PrivacyControls privacy={privacy} />,
    }} />
  );
}

createRoot(document.getElementById("root")!).render(<App />);
