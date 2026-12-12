import { startSceneSampler, type GameFrame } from "./scene-sampling";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import type { CaptureFailure, SceneRecognition } from "../../transport/protocol";
import { isFreshSceneFrame, type SceneEvent } from "./scene-events";
import { WorldState } from "./world-state";

const failureMessages: Record<CaptureFailure, string> = {
  permission: "画面授权已失效，请重新连接。",
  enumeration: "无法读取游戏窗口列表，请重试或重启伴侣。",
  missing: "未找到游戏窗口。请检查 COMPANION_WINDOW_TITLE 设置。",
  multiple: "检测到多个游戏窗口，请只保留一个游戏实例。",
  unavailable: "已找到游戏，但 Windows 未提供可采集的窗口。请恢复游戏窗口后重试。",
  focus: "游戏窗口已关闭或前台检测已停止，请重新连接。",
};

const maxScreenshotBytes = 1_000_000;
const textFrameWaitMs = 850;

type TrackProcessorConstructor = new (options: { track: MediaStreamTrack; maxBufferSize: number }) => {
  readable: ReadableStream<VideoFrame>;
};

async function readWindowFrame(track: MediaStreamTrack, signal: AbortSignal): Promise<VideoFrame | null> {
  const Processor = (globalThis as typeof globalThis & { MediaStreamTrackProcessor?: TrackProcessorConstructor }).MediaStreamTrackProcessor;
  if (!Processor || signal.aborted) return null;
  // Read from the source because a detached video element can stop presenting frames.
  const copy = track.clone();
  try {
    const reader = new Processor({ track: copy, maxBufferSize: 1 }).readable.getReader();
    const deadline = AbortSignal.any([signal, AbortSignal.timeout(textFrameWaitMs)]);
    const stop = () => void reader.cancel().catch(() => {});
    deadline.addEventListener("abort", stop, { once: true });
    try {
      // The first frame may have been cached before the player clicked Send.
      const { value: initial } = await reader.read();
      if (!initial) return null;
      const initialTimestamp = initial.timestamp;
      initial.close();
      while (!deadline.aborted) {
        const { value } = await reader.read();
        if (!value) return null;
        if (!deadline.aborted && value.timestamp > initialTimestamp) return value;
        value.close();
      }
      return null;
    } finally {
      deadline.removeEventListener("abort", stop);
      await reader.cancel().catch(() => {});
      reader.releaseLock();
    }
  } finally {
    copy.stop();
  }
}

function encodeJpeg(canvas: HTMLCanvasElement, quality: number): Blob | null {
  // JPEG toBlob can be deferred to renderer idle time even after the frame has been drawn.
  const prefix = "data:image/jpeg;base64,";
  const data = canvas.toDataURL("image/jpeg", quality);
  if (!data.startsWith(prefix)) return null;
  const binary = atob(data.slice(prefix.length));
  const bytes = new Uint8Array(binary.length);
  for (let index = 0; index < bytes.length; index++) bytes[index] = binary.charCodeAt(index);
  return new Blob([bytes], { type: "image/jpeg" });
}

export function useGameCapture() {
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const sessionRef = useRef<string | null>(null);
  const captureId = useRef<string | null>(null);
  const foreground = useRef(false);
  const [world] = useState(() => new WorldState());
  const [status, setStatus] = useState<"idle" | "connecting" | "ready" | "failed">("idle");
  const [captureError, setCaptureError] = useState("");
  const [samplingEnabled, setSamplingEnabled] = useState(false);
  const [captureFocus, setCaptureFocus] = useState({ active: false });
  const [sampleCount, setSampleCount] = useState(0);
  const [changedCount, setChangedCount] = useState(0);
  const [skippedCount, setSkippedCount] = useState(0);
  const [latestFrame, setLatestFrame] = useState<GameFrame | null>(null);
  const [scene, setScene] = useState<SceneRecognition | { status: "recognizing" }>();
  const [sceneEvents, setSceneEvents] = useState<SceneEvent[]>([]);
  const stopSampler = useRef<(() => void) | null>(null);

  useEffect(() => window.companion.onCapturedGameFocus((focused) => {
    foreground.current = focused;
    if (!focused) {
      stopSampler.current?.();
      world.invalidate();
      setLatestFrame(null);
    }
    setCaptureFocus({ active: focused });
  }), [world]);

  useLayoutEffect(() => {
    const video = videoRef.current;
    const sessionId = sessionRef.current;
    if (!samplingEnabled || !captureFocus.active || status !== "ready" || !video || !sessionId) return;
    const stop = startSceneSampler({ video, sessionId, world,
      isCurrent: () => videoRef.current === video && sessionRef.current === sessionId,
      setLatestFrame, setScene, setSceneEvents, setSampleCount, setChangedCount, setSkippedCount,
    });
    if (!stop) return;
    const cleanup = () => {
      if (stopSampler.current === cleanup) stopSampler.current = null;
      stop();
    };
    stopSampler.current = cleanup;
    return cleanup;
  }, [samplingEnabled, captureFocus, status, world]);

  function setSampling(enabled: boolean) {
    if (!enabled) {
      stopSampler.current?.();
      world.reset();
      setLatestFrame(null);
      setSampleCount(0);
      setChangedCount(0);
      setSkippedCount(0);
      setSceneEvents([]);
    }
    setSamplingEnabled(enabled);
  }

  function releaseCapture() {
    stopSampler.current?.();
    const video = videoRef.current;
    videoRef.current = null;
    foreground.current = false;
    setCaptureFocus({ active: false });
    sessionRef.current = null;
    captureId.current = null;
    world.reset();
    if (video) void window.companion.setCaptureGrant("game", false).catch(() => {});
    if (video?.srcObject instanceof MediaStream) {
      video.srcObject.getTracks().forEach((track) => track.stop());
      video.srcObject = null;
    }
  }

  useEffect(() => {
    window.addEventListener("pagehide", releaseCapture);
    return () => {
      window.removeEventListener("pagehide", releaseCapture);
      releaseCapture();
    };
  }, []);

  function failCapture(message: string) {
    if (!videoRef.current) return;
    setSampling(false);
    releaseCapture();
    setCaptureError(message);
    setStatus("failed");
  }

  useEffect(() => window.companion.onCaptureLost(() => failCapture(failureMessages.focus)), []);

  function disconnect() {
    setSampling(false);
    releaseCapture();
    setStatus("idle");
  }

  async function connect(existingSessionId: string | null = null) {
    if (status === "ready") {
      disconnect();
      return;
    }
    setStatus("connecting");
    setCaptureError("");
    const attempt = crypto.randomUUID();
    const started = performance.now();
    let step = "capture_permission";
    const log = (error?: string) => window.companion.recordMetric(attempt, {
      stage: step, ms: Math.round(performance.now() - started), error,
    });
    const video = document.createElement("video");
    video.muted = true;
    videoRef.current = video;
    try {
      await window.companion.setCaptureGrant("game", true);
      if (videoRef.current !== video) return;
      step = "capture_stream";
      const stream = await navigator.mediaDevices.getDisplayMedia({ video: true, audio: false });
      if (videoRef.current !== video) {
        stream.getTracks().forEach((track) => track.stop());
        return;
      }
      video.srcObject = stream;
      stream.getVideoTracks()[0].addEventListener("ended", () => {
        if (videoRef.current === video) {
          failCapture("游戏画面已中断，请恢复游戏窗口后重新连接。");
        }
      }, { once: true });
      step = "capture_video";
      await video.play();
      if (videoRef.current !== video) return;
      step = "capture_session";
      const sessionId = existingSessionId ?? await window.companion.startConversation();
      if (videoRef.current !== video) {
        if (!existingSessionId) await window.companion.closeConversation(sessionId);
        return;
      }
      sessionRef.current = sessionId;
      captureId.current = crypto.randomUUID();
      log();
      setStatus("ready");
    } catch (error) {
      if (videoRef.current !== video) return;
      log("media_error");
      const reason = await window.companion.captureFailure().catch(() => undefined);
      if (videoRef.current !== video) return;
      failCapture(reason ? failureMessages[reason] :
        step === "capture_session" ? "游戏画面已获取，但会话启动失败，请确认麦克风已授权后重试。" :
        step === "capture_permission" || (error instanceof Error && error.name === "NotAllowedError")
          ? "画面访问被拒绝，请检查屏幕捕获权限后重试。"
          : "Windows 无法启动画面，请恢复游戏窗口后重新连接。");
    }
  }

  function worldSnapshot() {
    const id = captureId.current;
    return id && foreground.current ? world.snapshot(id, Date.now()) : undefined;
  }

  function snapshot(expectedCaptureId?: string): Blob | null {
    const video = videoRef.current;
    const id = captureId.current;
    if (!foreground.current || !id || (expectedCaptureId && expectedCaptureId !== id) || !liveVideoTrack() ||
        !video?.videoWidth || video.readyState < HTMLMediaElement.HAVE_CURRENT_DATA) return null;
    return encodeSnapshot(video, video.videoWidth, video.videoHeight, id);
  }

  async function snapshotForText(signal: AbortSignal): Promise<Blob | null> {
    const track = liveVideoTrack();
    const id = captureId.current;
    if (!track || !id) return null;
    const frame = await readWindowFrame(track, signal);
    if (!frame) return null;
    try {
      if (signal.aborted || captureId.current !== id || liveVideoTrack() !== track) return null;
      return encodeSnapshot(frame, frame.displayWidth, frame.displayHeight, id);
    } finally {
      frame.close();
    }
  }

  function liveVideoTrack() {
    const stream = videoRef.current?.srcObject;
    const track = stream instanceof MediaStream ? stream.getVideoTracks()[0] : undefined;
    return track?.readyState === "live" && !track.muted ? track : undefined;
  }

  function encodeSnapshot(source: CanvasImageSource, width: number, height: number, id: string): Blob | null {
    const current = world.snapshot(id, Date.now()).current;
    const mapVisible = current.status === "confirmed" && current.scene === "map" &&
      latestFrame && latestFrame.sessionId === sessionRef.current && latestFrame.change !== "pending" &&
      isFreshSceneFrame(latestFrame.capturedAt, Date.now());
    const highResolution = !!mapVisible && width >= 1450;
    const canvas = document.createElement("canvas");
    canvas.width = Math.min(highResolution ? 1920 : 1280, width);
    canvas.height = Math.round(canvas.width * height / width);
    const context = canvas.getContext("2d");
    if (!context) return null;
    context.drawImage(source, 0, 0, canvas.width, canvas.height);
    const image = encodeJpeg(canvas, highResolution ? 0.95 : 0.8);
    if (image && image.size <= maxScreenshotBytes) return image;
    if (!highResolution) return null;
    const smaller = document.createElement("canvas");
    smaller.width = 1280;
    smaller.height = Math.round(smaller.width * canvas.height / canvas.width);
    const resized = smaller.getContext("2d");
    if (!resized) return null;
    resized.drawImage(canvas, 0, 0, smaller.width, smaller.height);
    const resizedImage = encodeJpeg(smaller, 0.8);
    return resizedImage && resizedImage.size <= maxScreenshotBytes ? resizedImage : null;
  }

  return {
    status, captureError, connect, disconnect, snapshot, snapshotForText, worldSnapshot, sessionId: sessionRef.current,
    samplingEnabled, setSampling, captureFocused: captureFocus.active, sampleCount, latestFrame,
    changedCount, skippedCount,
    scene, sceneEvents,
  };
}
