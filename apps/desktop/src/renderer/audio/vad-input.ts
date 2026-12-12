import { useEffect, useRef, useState } from "react";
import { attachPcmCapture, pcmSampleRate } from "./pcm-capture";
import { VoiceActivityDetector, type VadEvent, type VadSilenceMs } from "./vad";

export function useVadInput(
  deviceId: string | null,
  silenceMs: VadSilenceMs,
  analysisMode: () => "off" | "speech" | "interruption",
  onEvent: (event: VadEvent) => void,
  onFailure: () => void,
) {
  const handlers = useRef({ silenceMs, analysisMode, onEvent, onFailure });
  handlers.current = { silenceMs, analysisMode, onEvent, onFailure };
  const detector = useRef<VoiceActivityDetector | null>(null);
  const [status, setStatus] = useState<"off" | "opening" | "listening">("off");

  useEffect(() => {
    if (!deviceId) {
      setStatus("off");
      return;
    }
    const inputDevice = deviceId;
    const vad = new VoiceActivityDetector();
    detector.current = vad;
    let disposed = false;
    let stream: MediaStream | undefined;
    let context: AudioContext | undefined;
    let detach: (() => void) | undefined;
    let lastSequence: number | undefined;
    let suppressed = false;

    function dispose() {
      if (disposed) return;
      disposed = true;
      if (detector.current === vad) detector.current = null;
      vad.reset();
      detach?.();
      stream?.getTracks().forEach(track => track.stop());
      void context?.close().catch(() => {});
    }

    function fail() {
      if (disposed) return;
      dispose();
      setStatus("off");
      handlers.current.onFailure();
    }

    async function open() {
      setStatus("opening");
      try {
        const input = await navigator.mediaDevices.getUserMedia({
          audio: { deviceId: { exact: inputDevice }, echoCancellation: true, noiseSuppression: true },
        });
        if (disposed) {
          input.getTracks().forEach(track => track.stop());
          return;
        }
        stream = input;
        stream.getAudioTracks().forEach(track => track.addEventListener("ended", fail, { once: true }));
        context = new AudioContext({ sampleRate: pcmSampleRate });
        const source = context.createMediaStreamSource(stream);
        const stop = await attachPcmCapture(context, source, ({ sequence, pcm }) => {
          if (disposed) return;
          const gap = lastSequence !== undefined && sequence !== lastSequence + 1;
          lastSequence = sequence;
          const mode = handlers.current.analysisMode();
          if (mode === "off") {
            if (!suppressed) vad.reset(true);
            suppressed = true;
            return;
          }
          if (suppressed && mode === "interruption") vad.reset();
          suppressed = false;
          if (gap) {
            vad.reset(true);
            handlers.current.onEvent({ kind: "discard" });
            return;
          }
          const event = vad.accept(pcm, mode === "interruption", handlers.current.silenceMs);
          if (event) handlers.current.onEvent(event);
        }, fail);
        if (disposed) {
          stop();
          return;
        }
        detach = stop;
        await context.resume();
        if (!disposed) setStatus("listening");
      } catch {
        fail();
      }
    }

    window.addEventListener("pagehide", dispose);
    void open();
    return () => {
      window.removeEventListener("pagehide", dispose);
      dispose();
    };
  }, [deviceId]);

  return { status, discard: () => detector.current?.reset(true) };
}
