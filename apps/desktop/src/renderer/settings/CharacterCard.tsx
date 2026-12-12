import { useEffect, useState, type PointerEvent } from "react";
import type { VoiceStartupStatus } from "../../transport/protocol";

export function CharacterCard({ status, motion }: { status: VoiceStartupStatus; motion: boolean }) {
  const [visible, setVisible] = useState(false);
  const [speaking, setSpeaking] = useState(false);
  useEffect(() => {
    let active = true;
    let receivedVisibility = false;
    const unsubscribeVisibility = window.companion.onSettingsVisibility(value => {
      receivedVisibility = true;
      setVisible(value);
    });
    const unsubscribeSpeaking = window.companion.onAvatarSpeaking(setSpeaking);
    void window.companion.settingsVisible().then(value => {
      if (active && !receivedVisibility) setVisible(value);
    }).catch(() => {});
    return () => { active = false; unsubscribeVisibility(); unsubscribeSpeaking(); };
  }, []);

  function parallax(event: PointerEvent<HTMLElement>) {
    if (!motion || !visible || event.pointerType !== "mouse" ||
      window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    const card = event.currentTarget;
    const bounds = card.getBoundingClientRect();
    card.style.setProperty("--portrait-x", `${((event.clientX - bounds.left) / bounds.width - 0.5) * 12}px`);
    card.style.setProperty("--portrait-y", `${((event.clientY - bounds.top) / bounds.height - 0.5) * 10}px`);
  }

  return (
    <figure className="character-card" data-voice={status} data-motion={motion && visible} data-speaking={speaking}
      onPointerMove={parallax} onPointerLeave={event => {
        event.currentTarget.style.removeProperty("--portrait-x");
        event.currentTarget.style.removeProperty("--portrait-y");
      }}>
      <div className="character-orbit" aria-hidden="true" />
      <div className="character-stars" aria-hidden="true"><span>✦</span><span>✧</span><span>✦</span></div>
      <div className="character-stage">
        <span aria-hidden="true" style={{ fontSize: 90 }}>◉</span>
      </div>
      <figcaption><span>语音助手</span><small lang="en">Assistant</small></figcaption>
    </figure>
  );
}
