import type { Recording } from "./turn-state";
import type { WorldSnapshot } from "../vision/world-state";
import type { DiagnosticMetric, Fault, TurnResult } from "../../transport/protocol";
import type { TurnEvent } from "./turn-machine";

/**
 * 一次录音的生命周期：建立、封包、结束、取消。
 *
 * 这里只管「麦克风这一段」。录音交出去之后（提交给实时会话、等待回答、播报）
 * 属于回答侧，仍留在编排层，避免把两段状态机搅在一起。
 */
export function useTurnSession({
  active, capture, realtimeId, voiceSessionId, faultEnabled, fault, setFault,
  mark, discardAudio,
  dispatch, setMessage, setClip, setResult, setDiagnostics, setRealtimeTranscript, setDraft,
}: {
  active: { current: Recording | null };
  capture: { sessionId: string | null; captureFocused: boolean; worldSnapshot(): WorldSnapshot | undefined; snapshot(captureId?: string): Blob | null };
  realtimeId: string | null;
  voiceSessionId: string | null;
  faultEnabled: boolean;
  fault: Fault;
  setFault: (value: Fault) => void;
  mark: (session: Recording, stage: string, started: number, error?: string) => void;
  discardAudio: () => void;
  dispatch: (event: TurnEvent) => void;
  setMessage: (text: string) => void;
  setClip: (clip?: string) => void;
  setResult: (result: TurnResult | undefined) => void;
  setDiagnostics: (value: { id: string; metrics: DiagnosticMetric[] }) => void;
  setRealtimeTranscript: (value: undefined) => void;
  setDraft: (value: undefined) => void;
}) {
  function cancel(session: Recording, reason: string, error: "cancelled" | "timeout" | "media_error" = "cancelled") {
    if (active.current !== session) return;
    session.controller.abort();
    const stoppedAt = performance.now();
    if (session.sessionId) {
      window.companion.cancelRealtimeTurn(session.sessionId, session.id);
    }
    session.cancelled = true;
    if (session.source === "proactive") mark(session, "proactive", session.startedAt, error);
    else if (session.releasedAt !== undefined) mark(session, "turn_total", session.releasedAt, error);
    else mark(session, "recording", session.startedAt, error);
    setRealtimeTranscript(undefined);
    setDraft(undefined);
    active.current = null;
    clearTimeout(session.timer);
    dispatch({ type: "cancel", reason });
    setMessage(reason);
    return stoppedAt;
  }

  function sealRecording(session: Recording, releasedAt: number) {
    session.finishing = true;
    session.releasedAt = releasedAt;
    session.sealedAt = performance.now();
    mark(session, "recording", session.startedAt);
    if (session.sessionId) {
      dispatch({ type: "seal", releasedAt });
      if (session.gameTurn && (!voiceSessionId || capture.captureFocused)) {
        session.world = capture.worldSnapshot();
        session.image = Promise.resolve().then(() => active.current === session
          ? capture.snapshot(session.world?.capture_id) : null).catch(() => null);
      }
    }
  }

  function interrupt(session: Recording) {
    if (session.source === "auto") discardAudio();
    cancel(session, "已中断本轮，可以继续提问。");
  }

  function beginRecording() {
    if (active.current || !realtimeId) return;
    const source = "auto";
    const gameTurn = !!capture.sessionId && capture.captureFocused;
    const sessionId = realtimeId;
    const session: Recording = {
      id: crypto.randomUUID(),
      startedAt: performance.now(),
      metrics: [],
      fault: sessionId && faultEnabled ? fault : "",
      controller: new AbortController(),
      source,
      sessionId,
      gameTurn,
    };
    active.current = session;
    if (session.fault) setFault("");
    setDiagnostics({ id: session.id, metrics: [] });
    dispatch({ type: "start", turnId: session.id, source });
    setClip(undefined);
    setResult(undefined);
    setRealtimeTranscript(undefined);
    setDraft(undefined);
    return session;
  }

  return { beginRecording, cancel, interrupt, sealRecording };
}
