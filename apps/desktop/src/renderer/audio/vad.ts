import { pcmFrameBytes, pcmFrameMs } from "./pcm-capture";

// Include soft consonants before the continuous speech confirmation window.
const preRollFrames = 500 / pcmFrameMs;
const startFrames = 100 / pcmFrameMs;
const minStartRms = 0.014;
const interruptionStartFrames = 160 / pcmFrameMs;
const minInterruptionRms = 0.021;
const minVoicedFrames = 6;
const maxFrames = 30_000 / pcmFrameMs;
export type VadSilenceMs = 500 | 640;
export const defaultVadSilenceMs: VadSilenceMs = 500;

export type VadEvent =
  | { kind: "start"; frames: ArrayBuffer[] }
  | { kind: "chunk"; frame: ArrayBuffer }
  | { kind: "discard" }
  | { kind: "end"; frames: ArrayBuffer[]; frame: ArrayBuffer; trailingMs: number; limitReached: boolean };

export class VoiceActivityDetector {
  private preRoll: ArrayBuffer[] = [];
  private utterance: ArrayBuffer[] | null = null;
  private consecutive = 0;
  private openingDuringReply = false;
  private voiced = 0;
  private silence = 0;
  private noiseFloor = 0.004;
  private quietNeeded = 0;

  reset(waitForQuiet = false) {
    this.preRoll = [];
    this.utterance = null;
    this.consecutive = 0;
    this.voiced = 0;
    this.silence = 0;
    this.quietNeeded = waitForQuiet ? 10 : 0;
  }

  accept(pcm: ArrayBuffer, duringReply = false, silenceMs: VadSilenceMs = defaultVadSilenceMs): VadEvent | undefined {
    if (pcm.byteLength !== pcmFrameBytes) {
      const recording = this.utterance !== null;
      this.reset();
      return recording ? { kind: "discard" } : undefined;
    }
    const view = new DataView(pcm);
    let squares = 0;
    for (let offset = 0; offset < pcm.byteLength; offset += 2) {
      const sample = view.getInt16(offset, true) / 32768;
      squares += sample * sample;
    }
    const rms = Math.sqrt(squares / (pcmFrameBytes / 2));
    const threshold = Math.max(0.012, this.noiseFloor * 3);
    const voiced = rms >= threshold * (this.utterance ? 0.65 : 1);

    if (this.quietNeeded) {
      this.quietNeeded = voiced ? 10 : this.quietNeeded - 1;
      return;
    }

    if (!this.utterance) {
      if (!voiced) this.noiseFloor += (rms - this.noiseFloor) * 0.04;
      this.preRoll.push(pcm);
      if (this.preRoll.length > preRollFrames) this.preRoll.shift();
      if (this.openingDuringReply !== duringReply) {
        this.consecutive = 0;
        this.openingDuringReply = duringReply;
      }
      const openingVoiced = rms >= Math.max(threshold, duringReply ? minInterruptionRms : minStartRms);
      this.consecutive = openingVoiced ? this.consecutive + 1 : 0;
      if (this.consecutive < (duringReply ? interruptionStartFrames : startFrames)) return;
      this.utterance = this.preRoll;
      this.preRoll = [];
      this.voiced = this.consecutive;
      return { kind: "start", frames: [...this.utterance] };
    }

    this.utterance.push(pcm);
    if (voiced) this.voiced++;
    this.silence = voiced ? 0 : this.silence + 1;
    const limitReached = this.utterance.length >= maxFrames;
    if (!limitReached && this.silence * pcmFrameMs < silenceMs) return { kind: "chunk", frame: pcm };

    const eligible = this.voiced >= minVoicedFrames;
    const trailingMs = this.silence * pcmFrameMs;
    // Keep 120 ms after the last voiced frame to avoid trimming quiet consonants.
    const trim = Math.max(0, this.silence - 6);
    const frames = this.utterance.slice(0, this.utterance.length - trim);
    this.reset(limitReached);
    return eligible ? { kind: "end", frames, frame: pcm, trailingMs, limitReached } : { kind: "discard" };
  }
}
