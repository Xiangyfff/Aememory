import { useRef } from "react";

import { createSpeechPlayer, playSpeech } from "../audio/speech-player";
import type { TurnEvent } from "./turn-machine";
import type { Recording } from "./turn-state";

/**
 * 语音播报：流式 PCM 走 AudioContext 队列，整段 WAV 走 Audio 元素。
 *
 * 这里只负责「怎么播」，不决定「播什么」——回合一结束该关的 context、
 * 该清的队列由调用方在 playDirect 返回后处理。
 */
export function usePlayback({ active, mark, dispatch, setMessage }: {
  active: { current: Recording | null };
  mark: (session: Recording, stage: string, started: number, error?: string) => void;
  dispatch: (event: TurnEvent) => void;
  setMessage: (text: string) => void;
}) {
  function publishMouth(session: Recording, open: boolean | null) {
    if (active.current === session && !session.controller.signal.aborted) {
      window.companion.publishAvatarState(open === null ? "idle" : open ? "mouth-open" : "mouth-closed");
    }
  }
  function showCaption(session: Recording, text: string) {
    if (!session.captionActive) {
      session.captionActive = true;
      session.controller.signal.addEventListener("abort", () => {
        if (active.current === session) window.companion.publishCaption("clear");
      }, { once: true });
    }
    window.companion.publishCaption("show", text);
  }
  const { queueSpeech, queuePcm } = createSpeechPlayer<Recording>({
    isCurrent: (session) => active.current === session,
    mark,
    setPhase: (phase) => { if (phase === "playing") dispatch({ type: "speechStarted" }); },
    setMessage,
    onCaption: showCaption,
    onMouth: publishMouth,
  });
  const onStreamedSpeech = useRef(queueSpeech);
  onStreamedSpeech.current = queueSpeech;
  const onStreamedPcm = useRef(queuePcm);
  onStreamedPcm.current = queuePcm;

  async function playDirect(session: Recording, audio: ArrayBuffer, onStart: () => void, text?: string) {
    try {
      await playSpeech(audio, session.controller.signal, () => {
        if (text && active.current === session) showCaption(session, text);
        onStart();
      }, open => publishMouth(session, open));
    } finally {
      if (active.current === session && !session.controller.signal.aborted) window.companion.publishCaption("finish");
    }
  }

  return { onStreamedSpeech, onStreamedPcm, playDirect };
}
