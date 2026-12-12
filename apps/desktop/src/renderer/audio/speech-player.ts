import { connectSpeechOutput } from "./speech-volume";

export type SpeechPlayback = {
  controller: AbortController;
  firstAudioRecorded?: boolean;
  releasedAt?: number;
  speechQueue?: Promise<void>;
  pcmPlayer?: { context: AudioContext; analyser: AnalyserNode; next: number; receivedSeconds: number; startedAt?: number };
  speechFailed?: boolean;
  captionActive?: boolean;
};

type PlaybackCallbacks<T extends SpeechPlayback> = {
  isCurrent(session: T): boolean;
  mark(session: T, stage: string, started: number, error?: string): void;
  setPhase(phase: "playing" | "thinking"): void;
  setMessage(message: string): void;
  onCaption(session: T, text: string): void;
  onMouth(session: T, open: boolean | null): void;
};

function watchMouth(analyser: AnalyserNode, publish: (open: boolean | null) => void,
                    isActive = () => true) {
  const samples = new Float32Array(analyser.fftSize);
  let previous: boolean | undefined;
  const stop = () => {
    clearInterval(timer);
    publish(null);
  };
  const timer = setInterval(() => {
    if (!isActive()) {
      stop();
      return;
    }
    analyser.getFloatTimeDomainData(samples);
    const rms = Math.sqrt(samples.reduce((sum, sample) => sum + sample * sample, 0) / samples.length);
    const open = rms > (previous ? 0.015 : 0.032);
    if (open !== previous) publish(open);
    previous = open;
  }, 75);
  return stop;
}

export async function playSpeech(wav: ArrayBuffer, signal: AbortSignal, onPlaying: () => void,
                                 mouth?: (open: boolean | null) => void) {
  signal.throwIfAborted();
  const url = URL.createObjectURL(new Blob([wav], { type: "audio/wav" }));
  const player = new Audio(url);
  player.addEventListener("playing", onPlaying, { once: true });
  let timer: number | undefined;
  let abort: (() => void) | undefined;
  let context: AudioContext | undefined;
  let stopMouth: (() => void) | undefined;
  try {
    if (mouth) {
      context = new AudioContext();
      const analyser = context.createAnalyser();
      context.createMediaElementSource(player).connect(analyser);
      connectSpeechOutput(analyser, context);
      void context.resume().catch(() => {});
      player.addEventListener("playing", () => { stopMouth = watchMouth(analyser, mouth); }, { once: true });
    }
    await new Promise<void>((resolve, reject) => {
      player.addEventListener("ended", () => resolve(), { once: true });
      player.addEventListener("error", () => reject(new Error("Reply audio could not be played")), { once: true });
      abort = () => {
        player.pause();
        reject(signal.reason);
      };
      signal.addEventListener("abort", abort, { once: true });
      timer = window.setTimeout(() => reject(new Error("Reply playback timed out")), 120_000);
      void player.play().catch(reject);
    });
  } finally {
    stopMouth?.();
    if (context) void context.close().catch(() => {});
    clearTimeout(timer);
    if (abort) signal.removeEventListener("abort", abort);
    player.removeEventListener("playing", onPlaying);
    player.pause();
    player.removeAttribute("src");
    player.load();
    URL.revokeObjectURL(url);
  }
}

export function createSpeechPlayer<T extends SpeechPlayback>({ isCurrent, mark, setPhase, setMessage, onCaption, onMouth }: PlaybackCallbacks<T>) {
  function queueSpeech(session: T, wav: ArrayBuffer) {
    session.speechQueue = (session.speechQueue ?? Promise.resolve()).then(async () => {
      if (!isCurrent(session) || session.controller.signal.aborted || session.speechFailed) return;
      let playbackStarted = performance.now();
      try {
        await playSpeech(wav, session.controller.signal, () => {
          playbackStarted = performance.now();
          if (!session.firstAudioRecorded && session.releasedAt !== undefined) {
            session.firstAudioRecorded = true;
            mark(session, "first_audio", session.releasedAt);
          }
          setPhase("playing");
          setMessage("正在播报模型回答…");
        }, open => onMouth(session, open));
        if (isCurrent(session)) {
          mark(session, "playback", playbackStarted);
          setPhase("thinking");
        }
      } catch {
        if (isCurrent(session) && !session.controller.signal.aborted) {
          session.speechFailed = true;
          mark(session, "playback", playbackStarted, "playback_error");
        }
      }
    });
  }
  function queuePcm(session: T, audio: ArrayBuffer, caption?: string) {
    if (!isCurrent(session) || session.controller.signal.aborted || session.speechFailed) return;
    try {
      const first = !session.pcmPlayer;
      if (!session.pcmPlayer) {
        const context = new AudioContext();
        const analyser = context.createAnalyser();
        connectSpeechOutput(analyser, context);
        session.pcmPlayer = { context, analyser, next: 0, receivedSeconds: 0 };
        session.controller.signal.addEventListener("abort", () => void context.close().catch(() => {}), { once: true });
        void context.resume().catch(() => {
          session.speechFailed = true;
          session.controller.abort();
        });
      }
      const player = session.pcmPlayer;
      const { context } = player;
      const clip = context.createBuffer(1, audio.byteLength / 2, 24000);
      player.receivedSeconds += clip.duration;
      const waveform = clip.getChannelData(0);
      const pcm = new DataView(audio);
      for (let i = 0; i < waveform.length; i++) waveform[i] = pcm.getInt16(i * 2, true) / 32768;
      const output = context.createBufferSource();
      output.buffer = clip;
      output.connect(player.analyser);
      const start = Math.max(player.next, context.currentTime + (first ? 0.035 : 0.006));
      player.next = start + clip.duration;
      if (caption) {
        const showAtStart = () => {
          if (!isCurrent(session) || session.controller.signal.aborted || context.state === "closed") return;
          if (context.currentTime < start || context.state !== "running") {
            window.setTimeout(showAtStart, Math.max(10, (start - context.currentTime) * 1000));
          } else if (context.currentTime < start + clip.duration + 0.15) {
            onCaption(session, caption);
          }
        };
        window.setTimeout(showAtStart, Math.max(0, (start - context.currentTime) * 1000));
      }
      if (first) {
        const isPlayingSession = () => context.state !== "closed" && isCurrent(session) && !session.controller.signal.aborted;
        const startVisuals = () => {
          if (!isPlayingSession()) return;
          if (context.state !== "running" || context.currentTime < start) {
            window.setTimeout(startVisuals, 15);
            return;
          }
          player.startedAt = performance.now();
          session.firstAudioRecorded = true;
          if (session.releasedAt !== undefined) mark(session, "first_audio", session.releasedAt);
          setPhase("playing");
          watchMouth(player.analyser, open => onMouth(session, open), isPlayingSession);
        };
        window.setTimeout(startVisuals, Math.max(0, (start - context.currentTime) * 1000));
      }
      session.speechQueue = new Promise<void>(resolve => {
        const done = () => {
          session.controller.signal.removeEventListener("abort", done);
          resolve();
        };
        output.onended = done;
        session.controller.signal.addEventListener("abort", done, { once: true });
      });
      output.start(start);
    } catch {
      session.speechFailed = true;
      session.controller.abort();
    }
  }
  return { queueSpeech, queuePcm };
}
