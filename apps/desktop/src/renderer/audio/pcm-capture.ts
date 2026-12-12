export const pcmSampleRate = 16_000;
export const pcmFrameMs = 20;
export const pcmFrameBytes = pcmSampleRate * pcmFrameMs / 1000 * 2;

type PcmFrame = { sequence: number; pcm: ArrayBuffer };

export async function attachPcmCapture(
  context: AudioContext,
  source: MediaStreamAudioSourceNode,
  onFrame: (frame: PcmFrame) => void,
  onError: () => void,
): Promise<() => void> {
  if (context.sampleRate !== pcmSampleRate || !context.audioWorklet) {
    throw new Error("16 kHz AudioWorklet is unavailable");
  }
  await context.audioWorklet.addModule(new URL("pcm-worklet.js", window.location.href).href);
  if (context.state === "closed") return () => {};

  const sampler = new AudioWorkletNode(context, "companion-pcm", {
    channelCount: 1,
    channelCountMode: "explicit",
    outputChannelCount: [1],
  });
  sampler.port.onmessage = (event: MessageEvent<PcmFrame>) => onFrame(event.data);
  sampler.onprocessorerror = onError;
  source.connect(sampler);
  sampler.connect(context.destination);

  return () => {
    sampler.port.onmessage = null;
    sampler.port.close();
    sampler.onprocessorerror = null;
    source.disconnect(sampler);
    sampler.disconnect();
  };
}
