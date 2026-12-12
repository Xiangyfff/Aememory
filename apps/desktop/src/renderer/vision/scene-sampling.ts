import { FrameChangeDetector, type FrameChange } from "./frame-change";
import type { SceneRecognition } from "../../transport/protocol";
import { isFreshSceneFrame, type SceneEvent } from "./scene-events";
import type { WorldState } from "./world-state";

const sampleIntervalMs = 2_000;
const sampleWidth = 320;
export type GameFrame = {
  sessionId: string;
  capturedAt: number;
  image: ImageData;
  change: FrameChange;
};

type SamplerOptions = {
  video: HTMLVideoElement;
  sessionId: string;
  world: WorldState;
  isCurrent(): boolean;
  setLatestFrame(frame: GameFrame | null): void;
  setScene(scene?: SceneRecognition | { status: "recognizing" }): void;
  setSceneEvents(events: SceneEvent[]): void;
  setSampleCount(update: (count: number) => number): void;
  setChangedCount(update: (count: number) => number): void;
  setSkippedCount(update: (count: number) => number): void;
};

export function startSceneSampler({ video, sessionId, world, isCurrent, setLatestFrame, setScene, setSceneEvents,
  setSampleCount, setChangedCount, setSkippedCount }: SamplerOptions) {
  const track = (video.srcObject as MediaStream).getVideoTracks()[0];
  const canvas = document.createElement("canvas");
  const context = canvas.getContext("2d", { willReadFrequently: true });
  if (!context) return;
  const detector = new FrameChangeDetector();
  let lastCapturedAt: number | undefined;
  let timer: number;
  const captureFrame = () => {
    if (!isCurrent()) return;
    if (track.readyState === "live" && !track.muted && video.videoWidth &&
        video.readyState >= HTMLMediaElement.HAVE_CURRENT_DATA) {
      const width = Math.min(sampleWidth, video.videoWidth);
      const height = Math.max(1, Math.round(width * video.videoHeight / video.videoWidth));
      if (canvas.width !== width || canvas.height !== height) {
        canvas.width = width;
        canvas.height = height;
      }
      try {
        context.drawImage(video, 0, 0, width, height);
        const capturedAt = Date.now();
        if (lastCapturedAt !== undefined && !isFreshSceneFrame(lastCapturedAt, capturedAt)) clearFrame();
        const image = context.getImageData(0, 0, width, height);
        const change = detector.accept(image);
        lastCapturedAt = capturedAt;
        setLatestFrame({ sessionId, capturedAt, image, change });
        setSampleCount(count => count + 1);
        if (change === "changed") setChangedCount(count => count + 1);
        if (change === "unchanged") setSkippedCount(count => count + 1);
      } catch {
        clearFrame();
      }
    } else {
      clearFrame();
    }
    timer = window.setTimeout(captureFrame, sampleIntervalMs);
  };

  function clearFrame() {
    lastCapturedAt = undefined;
    detector.reset();
    world.invalidate();
    setLatestFrame(null);
  }

  function stop() {
    window.clearTimeout(timer);
    track.removeEventListener("mute", clearFrame);
    detector.reset();
    world.invalidate();
    canvas.width = 0;
    canvas.height = 0;
  }
  track.addEventListener("mute", clearFrame);
  captureFrame();
  return stop;
}
