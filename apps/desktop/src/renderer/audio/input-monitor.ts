import { attachPcmCapture, pcmFrameBytes, pcmFrameMs, pcmSampleRate } from "./pcm-capture";

type InputMonitorOptions = {
  sampleTrial: boolean;
  isMounted(): boolean;
  setLevel(level: number): void;
  setPcm(status: string): void;
};

export function startInputMonitor(stream: MediaStream, { sampleTrial, isMounted, setLevel, setPcm }: InputMonitorOptions) {
  let context: AudioContext;
  try {
    context = new AudioContext(sampleTrial ? { sampleRate: pcmSampleRate } : undefined);
  } catch (error) {
    if (!sampleTrial) throw error;
    context = new AudioContext();
  }
  const source = context.createMediaStreamSource(stream);
  const analyser = context.createAnalyser();
  source.connect(analyser);
  const samples = new Float32Array(analyser.fftSize);
  const interval = window.setInterval(() => {
    analyser.getFloatTimeDomainData(samples);
    let peak = 0;
    for (const sample of samples) peak = Math.max(peak, Math.abs(sample));
    setLevel(peak);
  }, 80);
  let stopSampling: (() => void) | undefined;
  let stopped = false;
  let samplerFailed = false;
  let frames = 0;
  let sequenceErrors = 0;
  let sizeErrors = 0;
  let expectedSequence = 0;
  if (sampleTrial) {
    setPcm("正在准备 PCM 采样…");
    const showFailure = () => {
      if (stopped) return;
      samplerFailed = true;
      setPcm("PCM 采样不可用，仍可回放试录。");
    };
    void attachPcmCapture(context, source, ({ sequence, pcm: frame }) => {
      frames++;
      if (sequence !== expectedSequence) sequenceErrors++;
      if (frame.byteLength !== pcmFrameBytes) sizeErrors++;
      expectedSequence = sequence + 1;
    }, showFailure).then((dispose) => {
      if (stopped) dispose();
      else {
        stopSampling = dispose;
        setPcm("正在采集 PCM 音频块…");
      }
    }).catch(showFailure);
  }

  const stop = () => {
    if (stopped) return;
    stopped = true;
    stopSampling?.();
    clearInterval(interval);
    void context.close().catch(() => {});
    setLevel(0);
    if (sampleTrial && !samplerFailed && isMounted()) {
      setPcm(frames
        ? `16 kHz · 单声道 · ${pcmFrameMs} ms/块 · ${frames} 块 · 序号异常 ${sequenceErrors} · 长度异常 ${sizeErrors}`
        : "未收到完整 PCM 音频块，请延长试录时间。");
    }
  };
  void context.resume().catch(() => {});
  return stop;
}
