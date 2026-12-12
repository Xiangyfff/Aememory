import type { Recording } from "./turn-state";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { useGameCapture } from "../vision/game-capture";
import { usePlayback } from "./usePlayback";
import { useRecording } from "./useRecording";
import { useProactive } from "./useProactive";
import { useTurnSession } from "./useTurnSession";
import { displayPhase, initialTurnState, reduceTurn, type TurnEvent, type TurnMachineState } from "./turn-machine";
import { pcmSampleRate } from "../audio/pcm-capture";
import { waitForAudioDelivery, wavFromPcm } from "../audio/speech-audio";
import { defaultVadSilenceMs, type VadEvent, type VadSilenceMs } from "../audio/vad";
import { useVadInput } from "../audio/vad-input";
import type { WorldSnapshot } from "../vision/world-state";
import type { DiagnosticMetric, EngineStatus, Fault, GameScene, RealtimeTranscript, TurnResult } from "../../transport/protocol";

const recordingLimit = 30_000;
const asrUnavailable = "火山流式识别未配置。请配置语音密钥后重启伴侣。";
export function useCompanionTurn({ engineStatus }: { engineStatus: EngineStatus }) {
  const [message, setMessage] = useState("启用后可选择麦克风。");
  const [turn, setTurn] = useState<TurnMachineState>(initialTurnState);
  const dispatch = useRef((event: TurnEvent) => setTurn(state => reduceTurn(state, event))).current;
  const phase = displayPhase(turn);
  useEffect(() => {
    if (turn.phase === "playing") return;
    window.companion.publishAvatarState(
      turn.phase === "failed" ? "error" :
      phase === "recording" ? "listening" :
      phase === "thinking" ? "thinking" :
      turn.lastCancel ? "interrupted" : "idle",
    );
  }, [turn.phase, turn.lastCancel, phase]);
  const busy = turn.phase !== "idle";
  const [clip, setClip] = useState<string>();
  const [result, setResult] = useState<TurnResult>();
  const [faultEnabled, setFaultEnabled] = useState(false);
  const [fault, setFault] = useState<Fault>("");
  const [diagnostics, setDiagnostics] = useState<{ id: string; metrics: DiagnosticMetric[] }>();
  const [autoEnabled, setAutoEnabled] = useState(false);
  const [autoOpening, setAutoOpening] = useState(false);
  const openingAuto = useRef(false);
  const [proactiveEnabled, setProactiveEnabled] = useState(false);
  const [voiceSessionId, setVoiceSessionId] = useState<string | null>(null);
  const liveVoiceId = useRef<string | null>(null);
  const [vadSilenceMs, setVadSilenceMs] = useState<VadSilenceMs>(defaultVadSilenceMs);
  const [realtimeTranscript, setRealtimeTranscript] = useState<RealtimeTranscript>();
  const [draft, setDraft] = useState<{ text: string; final: boolean }>();
  const gameFocus = useRef(false);
  const active = useRef<Recording | null>(null);
  const mounted = useRef(true);
  const capture = useGameCapture();
  const gameFocused = capture.captureFocused;
  gameFocus.current = gameFocused;
  const liveCaptureId = useRef(capture.sessionId);
  liveCaptureId.current = capture.sessionId;
  const realtimeId = voiceSessionId ?? capture.sessionId;

  useEffect(() => {
    void window.companion.faultSimulationEnabled().then(setFaultEnabled).catch(() => {});
  }, []);

  function addMetrics(session: Recording, metrics: DiagnosticMetric[]) {
    session.metrics.push(...metrics);
    setDiagnostics({ id: session.id, metrics: [...session.metrics] });
  }

  function recordMetric(session: Recording, metric: DiagnosticMetric) {
    addMetrics(session, [metric]);
    window.companion.recordMetric(session.id, metric);
  }

  function mark(session: Recording, stage: string, started: number, error?: string) {
    recordMetric(session, { stage, ms: Math.round(performance.now() - started), error });
  }

  useLayoutEffect(() => {
    const session = active.current;
    if (session?.releasedAt === undefined) return;
    if (!session.firstReplyRecorded && draft?.text.trim()) {
      session.firstReplyRecorded = true;
      mark(session, "first_reply", session.releasedAt);
    }
    if (!session.textRecorded && (result?.answer || draft?.final)) {
      session.textRecorded = true;
      mark(session, "text_ready", session.releasedAt);
    }
  }, [result, draft]);

  const { onStreamedSpeech, onStreamedPcm, playDirect } = usePlayback({ active, mark, dispatch, setMessage });

  const { devices, deviceId, setDeviceId, enabled, checking, enable } = useRecording({ mounted, setMessage });

  const { beginRecording, cancel, interrupt, sealRecording } = useTurnSession({
    active, capture, realtimeId, voiceSessionId, faultEnabled, fault, setFault,
    mark, discardAudio: () => vadInput.discard(),
    dispatch, setMessage, setClip, setResult, setDiagnostics, setRealtimeTranscript, setDraft,
  });

  async function sendTurnImage(session: Recording, sessionId: string, preparing: number) {
    let image: ArrayBuffer | null = null;
    try {
      const snapshot = await session.image;
      if (snapshot) image = await snapshot.arrayBuffer();
    } catch {
      image = null;
    }
    if (active.current !== session || session.controller.signal.aborted) return;
    mark(session, "prepare", preparing, !image && !session.world ? "missing_frame" : undefined);
    window.companion.sendRealtimeImage(sessionId, session.id, image);
  }

  async function playReply(session: Recording, sessionId: string, reply: TurnResult, started: number) {
    if (active.current !== session) return;
    if (reply.metrics) addMetrics(session, reply.metrics);
    setRealtimeTranscript(undefined);
    setResult(reply);
    if (reply.streamedSpeech) {
      if (!reply.answer) session.controller.abort();
      // The last PCM arrives on the push channel, independently of the IPC response.
      await session.audioDelivery?.delivered;
      await session.speechQueue;
      if (active.current === session && !session.controller.signal.aborted) {
        window.companion.publishCaption("finish");
      }
      if (!session.controller.signal.aborted && session.pcmPlayer) {
        if (session.pcmPlayer.startedAt !== undefined) mark(session, "playback", session.pcmPlayer.startedAt);
        await session.pcmPlayer.context.close().catch(() => {});
      }
      if (active.current === session && session.speechFailed) {
        setResult({ ...reply, speechWarning: "语音播报失败，可继续查看文字回答。" });
      }
    } else if (reply.answer) {
      setMessage("正在合成回复语音…");
      let playbackStarted: number | undefined;
      try {
        const speech = await window.companion.speakRealtimeTurn(sessionId, session.id, session.fault);
        if (active.current !== session) return;
        addMetrics(session, speech.metrics);
        if (!speech.audio) throw new Error("No speech audio");
        playbackStarted = performance.now();
        await playDirect(session, speech.audio, () => {
          playbackStarted = performance.now();
          session.firstAudioRecorded = true;
          mark(session, "first_audio", started);
          dispatch({ type: "speechStarted" });
          setMessage("正在播报模型回答…");
        }, reply.answer);
        if (active.current === session) mark(session, "playback", playbackStarted);
      } catch {
        if (active.current === session) {
          if (playbackStarted !== undefined) mark(session, "playback", playbackStarted, "playback_error");
          setResult({ ...reply, warning: "语音播报失败，可继续查看文字回答。" });
        }
      }
    }
  }

  async function completeRecording(session: Recording, audio: Blob, keepFrames: number) {
    let failed = false;
    if (audio.size) setClip(URL.createObjectURL(audio));
    const completed = session.limitReached ? "已到 30 秒录音上限，可以回放。" :
      "录音完成，可以回放。";
    try {
      if (audio.size && session.sessionId) {
        setMessage(session.gameTurn ? "正在识别语音并分析本轮画面…" : "正在识别语音并准备回复…");
        const started = session.releasedAt ?? performance.now();
        const preparing = session.sealedAt ?? started;
        session.audioDelivery = waitForAudioDelivery(session.controller.signal);
        dispatch({ type: "submitted", frames: keepFrames });
        const pending = window.companion.finishRealtimeTurn(session.sessionId, session.id, session.gameTurn, keepFrames, session.world);
        if (session.gameTurn) void sendTurnImage(session, session.sessionId, preparing);
        else mark(session, "prepare", preparing);
        const reply = await pending;
        dispatch({ type: "reply", streamed: !!reply.streamedSpeech });
        await playReply(session, session.sessionId, reply, started);
      }
      if (active.current === session) setMessage(audio.size ? completed : "这次没有录到音频，请再试一次。");
    } catch {
      failed = true;
      if (active.current === session) {
        window.companion.publishCaption("clear");
        dispatch({ type: "failed", error: "turn_failed" });
        if (session.source === "auto" && session.sessionId) {
          window.companion.cancelRealtimeTurn(session.sessionId, session.id);
        }
        if (session.releasedAt !== undefined) mark(session, "turn_total", session.releasedAt, audio.size ? undefined : "media_error");
        setResult({ warning: "本轮问答请求失败，录音仍可回放。" });
        setMessage(completed);
      }
    } finally {
      session.audioDelivery?.complete();
      if (active.current === session) {
        active.current = null;
        if (!failed) dispatch({ type: "finished" });
      }
    }
  }

  useLayoutEffect(() => {
    const session = active.current;
    if (!gameFocused && session?.source === "auto" && session.gameTurn && !session.finishing) {
      cancel(session, "已离开游戏，取消本轮录音。");
    }
  }, [gameFocused]);

  function handleVad(event: VadEvent) {
    const session = active.current;
    if (event.kind === "start") {
      if (!realtimeId) return;
      let stopMs: number | undefined;
      if (session) {
        if (!canInterruptByVoice(session)) return;
        const confirmedAt = performance.now();
        // Keep the detector's opening frames for the new recording.
        const stoppedAt = cancel(session, "已打断上一轮播报。");
        if (stoppedAt === undefined) return;
        stopMs = Math.round(stoppedAt - confirmedAt);
      }
      const recording = beginRecording();
      if (!recording) return;
      if (stopMs !== undefined) recordMetric(recording, { stage: "barge_in_stop", ms: stopMs });
      window.companion.startRealtimeTurn(realtimeId, recording.id, recording.fault, recording.gameTurn);
      window.companion.sendRealtimeAudio(realtimeId, recording.id, event.frames);
      recording.timer = window.setTimeout(() => {
        vadInput.discard();
        cancel(recording, "自动语音收音超时，等待下一句。", "timeout");
      }, recordingLimit + 1000);
      setMessage(stopMs === undefined ? "正在听，说完停顿一下即可提交。" : "已停止上一轮播报，正在听你的新问题。");
      return;
    }
    if (session?.source !== "auto" || session.finishing || !session.sessionId) return;
    if (event.kind === "discard") {
      cancel(session, "这段声音太短或采样不完整，等待下一句。");
    } else if (event.kind === "chunk") {
      window.companion.sendRealtimeAudio(session.sessionId, session.id, [event.frame]);
    } else if (event.kind === "end") {
      window.companion.sendRealtimeAudio(session.sessionId, session.id, [event.frame]);
      clearTimeout(session.timer);
      session.limitReached = event.limitReached;
      const releasedAt = Math.max(session.startedAt, performance.now() - event.trailingMs);
      sealRecording(session, releasedAt);
      mark(session, "vad_endpoint", releasedAt);
      const wav = wavFromPcm(event.frames);
      void completeRecording(session, new Blob([wav], { type: "audio/wav" }), event.frames.length);
    }
  }

  function canInterruptByVoice(session: Recording) {
    return !session.controller.signal.aborted &&
      (session.source === "proactive" || (session.source === "auto" && session.finishing && !!session.firstAudioRecorded));
  }

  const vadInput = useVadInput(
    autoEnabled && (voiceSessionId || gameFocused) && realtimeId && engineStatus === "ready" ? deviceId : null,
    vadSilenceMs,
    () => {
      if (!autoEnabled || (!liveVoiceId.current && !gameFocus.current) ||
        !realtimeId || engineStatus !== "ready") return "off";
      const session = active.current;
      if (!session || (session.source === "auto" && !session.finishing) ||
        (session.source === "proactive" && !session.firstAudioRecorded)) return "speech";
      return canInterruptByVoice(session) ? "interruption" : "off";
    },
    handleVad,
    () => {
      disableAuto();
      if (active.current?.source === "auto" && !active.current.finishing) {
        cancel(active.current, "自动语音麦克风已停止。", "media_error");
      } else if (!active.current) {
        setMessage("无法启动自动语音麦克风，请检查设备后重试。");
      }
    },
  );

  function disableAuto() {
    if (active.current?.source === "proactive") cancel(active.current, "主动交流已停止。");
    setAutoEnabled(false);
    const id = liveVoiceId.current ?? liveCaptureId.current;
    if (id) void window.companion.closeRealtime(id).catch(() => {});
  }

  const { playProactive } = useProactive({
    active, cancel, addMetrics, mark, dispatch, setMessage, playDirect, realtimeId,
    capture, enabled: proactiveEnabled, engineStatus,
    vadListening: vadInput.status === "listening", hasVoice: !!voiceSessionId, gameFocus,
  });

  async function enableAuto(startVoice = false) {
    let id = realtimeId;
    if ((!id && !startVoice) || openingAuto.current) return;
    const openingVoice = startVoice && !liveVoiceId.current;
    openingAuto.current = true;
    setAutoOpening(true);
    try {
      if (openingVoice) id = await window.companion.startConversation(true);
      if (!id) return;
      if (!mounted.current) {
        if (openingVoice) await window.companion.closeConversation(id);
        return;
      }
      if (openingVoice) {
        liveVoiceId.current = id;
        setVoiceSessionId(id);
      }
      const asrAvailable = await window.companion.openRealtime(id);
      if (mounted.current && (liveVoiceId.current ?? liveCaptureId.current) === id) {
        setAutoEnabled(asrAvailable);
        if (!asrAvailable) setMessage(asrUnavailable);
      }
    } catch {
      if (mounted.current) setMessage("无法连接本机实时语音，请重试。");
    } finally {
      openingAuto.current = false;
      if (mounted.current) setAutoOpening(false);
    }
  }

  function endVoice() {
    const id = liveVoiceId.current;
    if (!id) return;
    if (active.current) cancel(active.current, "已结束陪伴。");
    liveVoiceId.current = null;
    setVoiceSessionId(null);
    setAutoEnabled(false);
    capture.disconnect();
    setResult(undefined);
    setDraft(undefined);
    setRealtimeTranscript(undefined);
    setClip(undefined);
    setMessage("已结束陪伴。");
    void window.companion.closeConversation(id).catch(() => {});
  }

  const onRealtimeClosed = useRef(() => {});
  onRealtimeClosed.current = () => {
    setAutoEnabled(false);
    if (active.current?.source === "auto" || active.current?.source === "proactive") {
      cancel(active.current, "本机实时连接已断开，本轮已结束。");
    }
    else if (!active.current) setMessage("本机实时连接已断开，可以重新开启自动语音。");
  };
  useEffect(() => window.companion.onRealtimeClosed(() => onRealtimeClosed.current()), []);
  useEffect(() => window.companion.onRealtimeTranscript((transcript) => {
    const session = active.current;
    if (session?.source === "auto" && session.id === transcript.turnId) setRealtimeTranscript(transcript);
  }), []);
  useEffect(() => window.companion.onRealtimeReply((reply) => {
    const session = active.current;
    if (!session || (session.source !== "auto" && session.source !== "text") ||
        session.id !== reply.turnId || session.controller.signal.aborted) return;
    if (reply.kind === "text") {
      setDraft((current) => ({ text: (current?.text ?? "") + reply.text, final: false }));
    } else if (reply.kind === "final") {
      setDraft((current) => current && { ...current, final: true });
    } else if (reply.kind === "pcm") {
      onStreamedPcm.current(session, reply.audio, reply.caption);
    } else if (reply.kind === "audio") {
      onStreamedSpeech.current(session, reply.audio);
    } else if (reply.kind === "speech_end") {
      if (session.pcmPlayer) {
        recordMetric(session, { stage: "pcm_received", ms: Math.round(session.pcmPlayer.receivedSeconds * 1000) });
      }
      session.audioDelivery?.complete();
    }
  }), []);

  useEffect(() => {
    const session = active.current;
    if (!realtimeId || engineStatus !== "ready") setAutoEnabled(false);
    if (engineStatus === "failed") {
      capture.disconnect();
      liveVoiceId.current = null;
      setVoiceSessionId(null);
      if (session) cancel(session, "本地引擎已停止，重启后请重新连接。");
    } else if (session?.gameTurn && session.sessionId && session.sessionId !== capture.sessionId) {
      cancel(session, "游戏画面已断开，本轮已结束。");
    }
  }, [engineStatus, capture.sessionId, realtimeId]);

  useEffect(() => {
    const release = () => {
      mounted.current = false;
      const id = liveVoiceId.current;
      liveVoiceId.current = null;
      if (id) void window.companion.closeConversation(id).catch(() => {});
      const session = active.current;
      window.companion.publishCaption("clear");
      window.companion.publishAvatarState("idle");
      if (!session) return;
      active.current = null;
      session.controller.abort();
      clearTimeout(session.timer);
    };
    window.addEventListener("pagehide", release);
    return () => {
      window.removeEventListener("pagehide", release);
      release();
    };
  }, []);

  useEffect(() => () => {
    if (clip) URL.revokeObjectURL(clip);
  }, [clip]);

  return { active, autoEnabled, autoOpening, busy, cancel, capture, checking, clip, deviceId, devices, diagnostics, disableAuto, draft, enable, enableAuto, enabled, endVoice, engineStatus, fault, faultEnabled, gameFocused, interrupt, liveVoiceId, message, phase, proactiveEnabled, realtimeTranscript, result, setDeviceId, setFault, setMessage, setProactiveEnabled, setVadSilenceMs, vadInput, vadSilenceMs, voiceSessionId };
}
