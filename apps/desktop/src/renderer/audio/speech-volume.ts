let level = 1;
const gains = new Set<GainNode>();

export function setSpeechVolume(value: number) {
  level = value;
  for (const gain of gains) gain.gain.value = level;
}

export function connectSpeechOutput(analyser: AnalyserNode, context: AudioContext) {
  const gain = context.createGain();
  gain.gain.value = level;
  analyser.connect(gain);
  gain.connect(context.destination);
  gains.add(gain);
  const release = () => {
    if (context.state !== "closed") return;
    gains.delete(gain);
    context.removeEventListener("statechange", release);
  };
  context.addEventListener("statechange", release);
}
