class PcmFrameProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this.samplesPerFrame = Math.round(sampleRate * 0.02);
    this.sequence = 0;
    this.offset = 0;
    this.frame = new DataView(new ArrayBuffer(this.samplesPerFrame * 2));
  }

  process(inputs, outputs) {
    for (const channel of outputs[0] ?? []) channel.fill(0);
    const mono = inputs[0]?.[0];
    if (!mono) return true;

    for (const sample of mono) {
      const clamped = Math.max(-1, Math.min(1, sample));
      const signed = Math.round(clamped * (clamped < 0 ? 32768 : 32767));
      this.frame.setInt16(this.offset * 2, signed, true);
      this.offset++;
      if (this.offset === this.samplesPerFrame) {
        const pcm = this.frame.buffer;
        this.port.postMessage({ sequence: this.sequence++, pcm }, [pcm]);
        this.frame = new DataView(new ArrayBuffer(this.samplesPerFrame * 2));
        this.offset = 0;
      }
    }
    return true;
  }
}

registerProcessor("companion-pcm", PcmFrameProcessor);
