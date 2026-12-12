import { useEffect, useState } from "react";
import type { AvatarPreferences } from "../../transport/protocol";
import { setSpeechVolume } from "../audio/speech-volume";

export function AvatarControls({ onMotionChange }: { onMotionChange?: (enabled: boolean) => void }) {
  const [settings, setSettings] = useState<AvatarPreferences>();
  const [error, setError] = useState(false);
  useEffect(() => {
    let active = true;
    let receivedUpdate = false;
    function receive(value: AvatarPreferences) {
      if (!active) return;
      setSpeechVolume(value.muted ? 0 : value.volume / 100);
      onMotionChange?.(value.motion);
      setSettings(value);
      setError(false);
    }
    const unsubscribe = window.companion.onAvatarPreferences(value => {
      receivedUpdate = true;
      receive(value);
    });
    void window.companion.avatarPreferences().then(value => {
      if (!receivedUpdate) receive(value);
    }).catch(() => {});
    return () => { active = false; unsubscribe(); };
  }, [onMotionChange]);

  function update(value: Partial<AvatarPreferences>) {
    void window.companion.avatarPreferences(value).catch(() => setError(true));
  }
  if (!settings) return null;
  return <section className="avatar-controls" aria-labelledby="avatar-settings">
    <h2 id="avatar-settings">桌宠设置</h2>
    <label className="setting-row"><span>播报音量</span><span className="setting-range">
      <input type="range" min={0} max={100} value={settings.volume}
        onChange={event => update({ volume: event.target.valueAsNumber })} />
      <output>{settings.volume}%</output>
    </span></label>
    <label className="setting-row"><span>播报静音</span><input className="setting-switch" type="checkbox" checked={settings.muted}
      onChange={event => update({ muted: event.target.checked })} /></label>
    <label className="setting-row"><span>显示字幕</span><input className="setting-switch" type="checkbox" checked={settings.subtitles}
      onChange={event => update({ subtitles: event.target.checked })} /></label>
    <label className="setting-row"><span>字幕不透明度</span><span className="setting-range">
      <input type="range" min={30} max={100} value={settings.opacity}
        onChange={event => update({ opacity: event.target.valueAsNumber })} />
      <output>{settings.opacity}%</output>
    </span></label>
    <label className="setting-row"><span>角色动作</span><input className="setting-switch" type="checkbox" checked={settings.motion}
      onChange={event => update({ motion: event.target.checked })} /></label>
    {error && <p role="alert">无法更新桌宠设置。</p>}
  </section>;
}
