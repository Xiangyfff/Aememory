import { useEffect, useRef } from "react";

import type { DiagnosticMetric, ProactiveTrigger } from "../../transport/protocol";
import type { SceneEvent } from "../vision/scene-events";
import { ProactiveGate } from "./proactive";
import type { TurnEvent } from "./turn-machine";
import type { Recording } from "./turn-state";

/**
 * 主动交流：定时轮询 ProactiveGate，满足条件时发起一轮「只播报、不收音」的回合。
 *
 * 触发时机全是外部状态（游戏画面、记忆话题、是否在听），所以这里只做调度，
 * 真正的播报交给调用方注入的 playDirect。
 */
export function useProactive({ active, cancel, addMetrics, mark, dispatch, setMessage, playDirect, realtimeId, capture, enabled, engineStatus, vadListening, hasVoice, gameFocus }: {
  active: { current: Recording | null };
  cancel: (session: Recording, reason: string) => void;
  addMetrics: (session: Recording, metrics: DiagnosticMetric[]) => void;
  mark: (session: Recording, stage: string, started: number, error?: string) => void;
  dispatch: (event: TurnEvent) => void;
  setMessage: (text: string) => void;
  playDirect: (session: Recording, audio: ArrayBuffer, onStart: () => void, text?: string) => Promise<void>;
  realtimeId: string | null;
  capture: { samplingEnabled: boolean; captureFocused: boolean; sceneEvents: SceneEvent[] };
  enabled: boolean;
  engineStatus: string;
  vadListening: boolean;
  hasVoice: boolean;
  gameFocus: { current: boolean };
}) {
  const gate = useRef(new ProactiveGate());

  async function playProactive(id: string, trigger: ProactiveTrigger) {
    if (active.current) return;
    const session: Recording = {
      id: crypto.randomUUID(), startedAt: performance.now(), metrics: [], fault: "",
      controller: new AbortController(), source: "proactive", sessionId: id,
      gameTurn: trigger.kind === "scene", topicId: trigger.kind === "topic" ? trigger.id : undefined,
      proactiveScene: trigger.kind === "scene" ? trigger.scene : undefined,
    };
    active.current = session;
    dispatch({ type: "start", turnId: session.id, source: "proactive" });
    setMessage("正在准备主动交流…");
    try {
      const speech = await window.companion.speakProactive(id, session.id, trigger);
      if (active.current !== session) return;
      addMetrics(session, speech.metrics);
      if (!speech.audio) {
        setMessage(trigger.kind === "recall" ? "暂时没有要回顾的事。" : "这次主动交流没有播报。");
        return;
      }
      await playDirect(session, speech.audio, () => {
        session.firstAudioRecorded = true;
        window.companion.confirmProactivePlayback(id, session.id);
        mark(session, "proactive", session.startedAt);
        dispatch({ type: "speechStarted" });
        setMessage(speech.text ?? "正在主动交流…");
      }, speech.text);
      if (active.current === session) setMessage("你可以接着说，也可以继续游玩。");
    } catch {
      if (active.current === session) setMessage("主动交流暂时无法播报。");
    } finally {
      if (active.current === session) {
        active.current = null;
        dispatch({ type: "finished" });
      }
    }
  }

  const tick = useRef(() => {});
  tick.current = () => {
    const playing = active.current;
    const listening = enabled && engineStatus === "ready" && vadListening && (hasVoice || gameFocus.current);
    const sceneReady = capture.samplingEnabled && capture.captureFocused;
    if (playing?.source === "proactive" && (!listening ||
      (playing.gameTurn && (!sceneReady || capture.sceneEvents[0]?.scene !== playing.proactiveScene)))) {
      cancel(playing, "主动交流已停止。");
    }
    const trigger = gate.current.poll(Date.now(), realtimeId, listening && !playing,
      sceneReady ? capture.sceneEvents[0] : undefined, undefined);
    if (trigger && realtimeId) void playProactive(realtimeId, trigger);
  };

  useEffect(() => {
    if (!enabled) return;
    gate.current.reset(Date.now());
    const timer = window.setInterval(() => tick.current(), 200);
    return () => window.clearInterval(timer);
  }, [enabled]);

  return { playProactive };
}
