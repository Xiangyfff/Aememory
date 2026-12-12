import { useCompanionTurn } from "./useCompanionTurn";
import { useVoiceAutostart } from "./useVoiceAutostart";
import type { EngineStatus, Fault, GameScene, VoiceStartupStatus } from "../../transport/protocol";
import { defaultVadSilenceMs, type VadSilenceMs } from "../audio/vad";

const phaseLabel = { idle: "空闲", recording: "录音", thinking: "思考", playing: "播放" };
const sceneLabels: Record<GameScene, string> = {
  map: "地图", terminal: "终端", "character-event-convene": "角色活动招募", "weapon-event-convene": "武器活动招募", inventory: "背包",
  character: "角色详情", shop: "商城", activities: "活动", overworld: "大世界", unknown: "未知",
};
const sceneEventTime = new Intl.DateTimeFormat("zh-CN", {
  hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23",
});
const stageLabels: Record<string, string> = {
  recording: "录音", vad_endpoint: "停顿到自动提交", prepare: "准备录音与截图", validate_media: "验证媒体",
  image_wait: "等待本轮截图", validate_image: "验证本轮截图", asr: "普通话转写",
  asr_first_partial: "开口确认到首段识别结果", asr_stream: "流式普通话识别",
  asr_finalize: "引擎提交录音结束到最终转写",
  vision: "模型回答", tts: "语音合成", engine_turn: "引擎问答", engine_speech: "引擎播报请求",
  tts_cloud: "豆包云端合成", tts_local: "Sherpa 本地合成", tts_sovits: "GPT-SoVITS 本地合成",
  tts_sovits_request: "GPT-SoVITS 服务请求",
  tts_sovits_ready_wait: "等待 GPT-SoVITS 就绪",
  tts_first_segment_ready: "首段回答文字到可送去合成", tts_first_pcm: "开始合成到首块音频",
  first_reply: "结束录音到首次显示回答", text_ready: "结束录音到完整回答", first_audio: "结束录音到首声", playback: "音频播放",
  pcm_received: "收到的流式音频时长",
  barge_in_stop: "确认插话到停止播放",
  map_detail_ocr: "本机读取地图文字", local_retrieval: "本地资料检索", context_build: "组装上下文",
  reply_text: "纯文字回答", reply_image: "带图回答",
  turn_total: "结束录音到本轮结束", turn_request: "提交问答", speech_request: "请求播报",
  proactive: "主动交流准备",
};
const faultOptions: Record<Fault, string> = {
  "": "无", asr_timeout: "转写超时", vision_error: "图文模型失败", tts_error: "语音合成失败",
};
export function CompanionPanel({ engineStatus, onVoiceStatus }: {
  engineStatus: EngineStatus; onVoiceStatus?: (status: VoiceStartupStatus) => void;
}) {
  const { active, autoEnabled, autoOpening, busy, cancel, capture, checking, clip, deviceId, devices, diagnostics, disableAuto, draft, enable, enableAuto, enabled, endVoice, fault, faultEnabled, gameFocused, interrupt, liveVoiceId, message, phase, proactiveEnabled, realtimeTranscript, result, setDeviceId, setFault, setMessage, setProactiveEnabled, setVadSilenceMs, vadInput, vadSilenceMs, voiceSessionId } = useCompanionTurn({ engineStatus });
  useVoiceAutostart({ engineStatus, enabled, checking, deviceId, autoOpening, autoEnabled, voiceSessionId, busy,
    vadStatus: vadInput.status, enable, enableAuto, onStatus: onVoiceStatus });
  return (
    <section aria-labelledby="mic-heading">
      <h2 id="mic-heading">陪伴</h2>
      <p role="status" aria-label="交互状态">{phaseLabel[phase]}</p>
      {busy && <button type="button" onClick={() => {
        if (active.current) interrupt(active.current);
      }}>中断本轮</button>}
      {!enabled && <button disabled={checking} onClick={() => void enable()}>启用麦克风</button>}
      {enabled && (
        <>
          <label htmlFor="microphone">输入设备</label>{" "}
          <select id="microphone" disabled={busy} value={deviceId} onChange={(event) => setDeviceId(event.target.value)}>
            {!devices.length && <option value="">没有可用设备</option>}
            {devices.map((device, index) => (
              <option key={device.deviceId} value={device.deviceId}>
                {device.label || `麦克风 ${index + 1}`}
              </option>
            ))}
          </select>
          <section aria-labelledby="voice-heading">
            <h3 id="voice-heading">语音陪伴</h3>
            {(!voiceSessionId || !autoEnabled) && (
              <button type="button"
                disabled={busy || autoOpening || !deviceId || engineStatus !== "ready" ||
                  capture.status === "connecting"}
                onClick={() => void enableAuto(true)}>
                {autoOpening ? "正在连接…" : voiceSessionId ? "恢复语音陪伴" : "开始语音陪伴"}
              </button>
            )}
            {voiceSessionId && <button type="button" onClick={endVoice}>结束陪伴</button>}
            <p>{voiceSessionId && autoEnabled
              ? vadInput.status === "listening"
                ? capture.captureFocused ? "麦克风已开启。游戏前台的提问可结合当前画面。"
                  : "麦克风已开启。说完停顿一下即可提交，戴耳机时可以开口打断播报。"
                : "正在准备陪伴麦克风…"
              : "开始后会打开麦克风，切到其他应用时也会保持监听，直到你结束陪伴。"}</p>
          </section>
          <label><input type="checkbox" checked={proactiveEnabled} onChange={event => {
            setProactiveEnabled(event.target.checked);
            if (!event.target.checked && active.current?.source === "proactive") {
              cancel(active.current, "主动交流已关闭。");
            }
          }} /> 主动交流</label>
          {proactiveEnabled && <p>自动语音监听时才会开口。开启画面采样可接收场景提醒；语音陪伴可提起你勾选的下次话题。</p>}
          {faultEnabled && (
            <p>
              <label htmlFor="next-fault">下轮模拟故障</label>{" "}
              <select id="next-fault" disabled={busy} value={fault} onChange={(event) => setFault(event.target.value as Fault)}>
                {Object.entries(faultOptions).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
              </select>
            </p>
          )}
          <button disabled={capture.status !== "ready" && (busy || autoOpening || engineStatus !== "ready" || capture.status === "connecting")}
            onClick={() => {
              if (capture.status === "ready" && active.current?.gameTurn && active.current.sessionId) {
                cancel(active.current, "已断开游戏画面，本轮已结束。");
              }
              void capture.connect(liveVoiceId.current);
            }}>
            {capture.status === "ready" ? voiceSessionId ? "断开游戏画面" : "断开游戏画面与云端问答"
              : capture.status === "connecting" ? "正在查找游戏窗口…"
              : capture.status === "failed" ? "重新连接游戏画面" : "连接游戏画面并启用云端问答"}
          </button>
          <p>{capture.status === "failed"
            ? capture.captureError
            : "提问录音发给语音识别服务，转写、本轮截图和近期对话发给回答服务。语音陪伴期间断开画面可继续聊天。"}</p>
          {capture.status === "ready" && (
            <>
              <div>
                <button type="button" aria-pressed={capture.samplingEnabled}
                  onClick={() => capture.setSampling(!capture.samplingEnabled)}>
                  {capture.samplingEnabled ? "关闭本机画面采样" : "开启本机画面采样"}
                </button>
                {capture.samplingEnabled && <p role="status" aria-label="本机画面采样状态">
                  {capture.latestFrame
                    ? `采样中 · ${capture.latestFrame.image.width} × ${capture.latestFrame.image.height}`
                    : capture.captureFocused ? "等待有效画面" : "采样暂停，切回已连接的游戏窗口继续"}
                  { " · " }本次已采样 {capture.sampleCount} 帧
                  { " · " }确认变化 {capture.changedCount} 次
                  { " · " }跳过重复或小变化 {capture.skippedCount} 帧
                  {capture.latestFrame?.change === "pending" && " · 正在确认画面变化"}
                </p>}
                {capture.samplingEnabled && capture.latestFrame && <p role="status" aria-label="本机场景识别">
                  {capture.scene?.status === "ready"
                    ? `当前界面 · ${sceneLabels[capture.scene.scene]}${capture.scene.category ? ` · ${capture.scene.category}` : ""}`
                    : capture.scene?.status === "language-unavailable" ? "Windows 缺少简体中文 OCR 语言组件"
                    : capture.scene?.status === "failed" ? "本机文字识别失败"
                    : "正在识别当前界面"}
                </p>}
                {capture.samplingEnabled && <section aria-labelledby="scene-events-heading">
                  <h3 id="scene-events-heading">最近场景</h3>
                  {capture.sceneEvents.length ? <ol>
                    {capture.sceneEvents.map(event => <li key={`${event.capturedAt}-${event.scene}`}>
                      <time dateTime={new Date(event.capturedAt).toISOString()}>{sceneEventTime.format(event.capturedAt)}</time>
                      { " · " }{sceneLabels[event.scene]}
                    </li>)}
                  </ol> : <p>还没有识别到场景。</p>}
                </section>}
              </div>
              {!voiceSessionId && <><button type="button" disabled={autoOpening || (!autoEnabled && (busy || !deviceId))}
                onClick={() => {
                  if (autoEnabled) {
                    if (active.current?.source === "auto") interrupt(active.current);
                    disableAuto();
                  } else {
                    void enableAuto();
                  }
                }}>{autoOpening ? "正在连接…" : autoEnabled ? "关闭自动语音" : "开启自动语音"}</button>
              <p>{autoEnabled
                ? !gameFocused ? "自动语音已开启，切回游戏开始监听。"
                  : vadInput.status !== "listening" ? "正在准备自动语音麦克风…"
                    : phase === "playing" || (phase === "thinking" && active.current?.firstAudioRecorded) ? "可以开口打断播报。"
                      : phase === "thinking" ? "正在准备回复。"
                      : "自动语音监听中。"
                : "开启后只在游戏前台监听。确认开口后即开始向火山语音识别服务发送本轮语音。"}</p></>}
            </>
          )}
          {autoEnabled && <p>
            <label htmlFor="vad-silence">自动语音收尾</label>{" "}
            <select id="vad-silence" disabled={busy} value={vadSilenceMs} onChange={(event) => {
              setVadSilenceMs(event.target.value === "640" ? 640 : defaultVadSilenceMs);
            }}>
              <option value="640">标准（640 ms）</option>
              <option value={defaultVadSilenceMs}>快速（{defaultVadSilenceMs} ms，试用）</option>
            </select>
          </p>}
        </>
      )}
      <p role="status">{message}</p>
      {clip && <audio controls src={clip} aria-label="本轮录音回放" />}
      {realtimeTranscript && <p role="status"><strong>最终转写</strong> {realtimeTranscript.text}</p>}
      {result?.transcript && <p><strong>普通话转写</strong> {result.transcript}</p>}
      {(result?.answer || draft?.text) && <p><strong>{result?.warning && !result.answer ? "未完成的回答" : "模型回答"}</strong> {result?.answer ?? draft?.text}</p>}
      {result?.warning && <p role="alert">{result.warning}</p>}
      {result?.speechWarning && <p role="alert">{result.speechWarning}</p>}
      {!!result?.sources?.length && <section aria-label="本轮查到的游戏资料">
        <p>本轮查到的游戏资料</p>
        <ul>{result.sources.map(source => <li key={source.url}><button type="button"
          onClick={() => void window.companion.openKnowledgeSource(source.url).catch(() => setMessage("无法打开资料来源。"))}>
          {source.title}
          {source.version && source.version !== "未知" ? ` · ${source.version}` : ""}
          {source.revision && source.revision !== "未知" ? ` · 修订 ${source.revision}` : ""}
        </button></li>)}</ul>
      </section>}
      {diagnostics && (
        <details className="turn-diagnostics">
          <summary>最近一轮诊断</summary>
          {result?.reply_mode && <p>{result.reply_mode === "text" ? "本轮仅文字" : "本轮带图"}</p>}
          {result?.visual_evidence && <p>画面依据 · {{
            current_scene: "当前场景", recent_scene: "近期场景记录", past_detail_unavailable: "缺少当时的画面",
            map_ocr: "本机地图 OCR", image: "本轮截图",
          }[result.visual_evidence]}</p>}
          {!!result?.memory_matches && <p>引用候选记忆 {result.memory_matches} 条</p>}
          <p><code>{diagnostics.id}</code></p>
          <ul>{diagnostics.metrics.map((metric, index) => (
            <li key={index}>{stageLabels[metric.stage] ?? metric.stage} · {metric.ms} ms
              {metric.error && <> · <code>{metric.error}</code></>}
            </li>
          ))}</ul>
        </details>
      )}
    </section>
  );
}
