import { useCallback, useEffect, useRef, useState } from "react";

const consentKey = "companion.voice-startup.v1";
type Consent = "consent" | "paused" | "allowed";

export function usePrivacy() {
  const [consent, setConsent] = useState<Consent>(() => {
    try {
      const saved = localStorage.getItem(consentKey);
      return saved === "allowed" || saved === "paused" ? saved : "consent";
    } catch {
      return "consent";
    }
  });
  const currentConsent = useRef(consent);
  const request = useRef(0);
  const opening = useRef(false);
  const [enabled, setEnabled] = useState(false);
  const [error, setError] = useState(false);

  const save = useCallback((value: Consent) => {
    currentConsent.current = value;
    setConsent(value);
    try { localStorage.setItem(consentKey, value); } catch { /* Applies for this launch. */ }
  }, []);

  const resume = useCallback(async () => {
    if (opening.current) return;
    const id = ++request.current;
    opening.current = true;
    try {
      await window.companion.setCaptureEnabled(true);
      if (id !== request.current) return;
      save("allowed");
      setEnabled(true);
      setError(false);
    } catch {
      if (id === request.current) setError(true);
    } finally {
      if (id === request.current) opening.current = false;
    }
  }, [save]);

  const pause = useCallback(() => {
    request.current++;
    opening.current = false;
    if (currentConsent.current !== "consent") save("paused");
    setEnabled(false);
    void window.companion.setCaptureEnabled(false).catch(() => setError(true));
  }, [save]);
  useEffect(() => window.companion.onCapturePauseRequested(pause), [pause]);
  useEffect(() => window.companion.onCaptureResumeRequested(() => {
    if (currentConsent.current === "consent") window.companion.showCaptureSetup();
    else void resume();
  }), [resume]);
  useEffect(() => {
    if (currentConsent.current === "allowed") void resume();
    else if (currentConsent.current === "consent") window.companion.showCaptureSetup();
  }, [resume]);
  useEffect(() => {
    if (!enabled) window.companion.publishVoiceStatus(error ? "attention" :
      consent === "allowed" ? "starting" : consent);
  }, [consent, enabled, error]);

  return { acknowledged: consent !== "consent", enabled, error, resume, pause };
}

export function PrivacyControls({ privacy }: { privacy: ReturnType<typeof usePrivacy> }) {
  const notice = (
    <ul>
      <li>同意后，桌宠每次启动会自动打开麦克风，切换应用后也能继续听你说话。右键暂停交互后，下次启动仍保持暂停。</li>
      <li>开口检测在本机运行，确认开口后才向火山语音识别服务发送本轮音频。录音回放保留在本机。</li>
      <li>纯语音陪伴会将转写和近期问答发给回答服务，将文字回复发给语音合成服务。</li>
      <li>连接画面后，应用只读取所选游戏窗口。本轮需要看图时，才会把截图发送给云端识图服务。</li>
      <li>本机画面采样可以单独开启。已连接的游戏窗口在前台时，每两秒取一帧，在本机检测画面变化。采样帧只在内存中保留至下一帧到来或采样暂停。</li>
      <li>成功问答的转写和回复保存到本机，退出后仍可在「回顾」里查看。长期记忆提炼默认开启。同一会话每积累 8 条未整理的文字消息，后台会将这批文字发给云端模型，提炼出的经历和记忆保存在本机。</li>
      <li>原始音频和截图仅在内存中处理。日志记录轮次、阶段、耗时和错误码。暂停或结束会话会清空内存中的短期历史，已保存的对话和记忆仍可查看。</li>
    </ul>
  );

  return (
    <section aria-labelledby="privacy-heading">
      <h2 id="privacy-heading">隐私与数据</h2>
      {privacy.acknowledged ? <details><summary>查看数据处理说明</summary>{notice}</details> : notice}
      <p role="status">{privacy.enabled ? "已允许语音陪伴。游戏画面需单独连接。"
        : privacy.acknowledged ? "采集已暂停或尚未就绪。" : "等你同意后开始语音陪伴。"}</p>
      {privacy.enabled
        ? <button onClick={privacy.pause}>暂停采集</button>
        : <button className="primary-action" onClick={() => void privacy.resume()}>
          {privacy.acknowledged ? "恢复陪伴" : "允许并开始语音陪伴"}
        </button>}
      {privacy.error && <p role="alert">无法更新采集状态，请重新打开伴侣。</p>}
    </section>
  );
}
