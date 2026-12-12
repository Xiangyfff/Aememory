import { pcmSampleRate } from "./pcm-capture";

export function waitForAudioDelivery(signal: AbortSignal) {
  let complete: () => void = () => {};
  const delivered = new Promise<void>(resolve => {
    complete = () => {
      signal.removeEventListener("abort", complete);
      resolve();
    };
    if (signal.aborted) complete();
    else signal.addEventListener("abort", complete, { once: true });
  });
  return { delivered, complete };
}

function makeWav(byteLength: number) {
  const output = new ArrayBuffer(44 + byteLength);
  const view = new DataView(output);
  const bytes = new Uint8Array(output);
  const encoder = new TextEncoder();
  bytes.set(encoder.encode("RIFF"), 0);
  view.setUint32(4, output.byteLength - 8, true);
  bytes.set(encoder.encode("WAVEfmt "), 8);
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true);
  view.setUint16(22, 1, true);
  view.setUint32(24, pcmSampleRate, true);
  view.setUint32(28, pcmSampleRate * 2, true);
  view.setUint16(32, 2, true);
  view.setUint16(34, 16, true);
  bytes.set(encoder.encode("data"), 36);
  view.setUint32(40, byteLength, true);
  return output;
}

export function wavFromPcm(frames: ArrayBuffer[]): ArrayBuffer {
  const wav = makeWav(frames.reduce((length, frame) => length + frame.byteLength, 0));
  const output = new Uint8Array(wav);
  let offset = 44;
  for (const frame of frames) {
    output.set(new Uint8Array(frame), offset);
    offset += frame.byteLength;
  }
  return wav;
}

export async function wavForSpeech(recording: Blob): Promise<ArrayBuffer> {
  const decoder = new OfflineAudioContext(1, 1, pcmSampleRate);
  const decoded = await decoder.decodeAudioData(await recording.arrayBuffer());
  const frames = Math.min(decoded.length, pcmSampleRate * 30);
  const samples = decoded.getChannelData(0);
  const output = makeWav(frames * 2);
  const view = new DataView(output);
  for (let frame = 0; frame < frames; frame++) {
    let value = samples[frame];
    if (decoded.numberOfChannels > 1) value = (value + decoded.getChannelData(1)[frame]) / 2;
    const clamped = Math.max(-1, Math.min(1, value));
    view.setInt16(44 + frame * 2, Math.round(clamped * (clamped < 0 ? 32768 : 32767)), true);
  }
  return output;
}

/** 把 16 kHz 单声道 WAV 切成服务端期望的等长 PCM 帧。 */
export function pcmFrames(wav: ArrayBuffer, frameBytes = 640): ArrayBuffer[] {
  const frames: ArrayBuffer[] = [];
  for (let offset = 44; offset < wav.byteLength; offset += frameBytes) {
    frames.push(wav.slice(offset, Math.min(offset + frameBytes, wav.byteLength)));
  }
  return frames;
}
