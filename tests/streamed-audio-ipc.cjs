const assert = require("node:assert/strict");
const path = require("node:path");
const { buildSync } = require("../apps/desktop/node_modules/esbuild");

function loadModule(file) {
  const bundle = buildSync({
    entryPoints: [path.join(__dirname, "../apps/desktop/src", file)],
    platform: "node", bundle: true, write: false, format: "cjs",
  });
  const compiled = { exports: {} };
  new Function("module", "exports", bundle.outputFiles[0].text)(compiled, compiled.exports);
  return compiled.exports;
}

class Socket extends EventTarget {
  static OPEN = 1;
  static active;
  readyState = Socket.OPEN;
  bufferedAmount = 0;
  sent = [];

  constructor() {
    super();
    Socket.active = this;
  }
  send(data) { this.sent.push(data); }
  close() {
    this.dispatchEvent(new Event("close"));
  }
  receive(data) {
    this.dispatchEvent(new MessageEvent("message", { data }));
  }
}

async function main() {
  const { nextVoiceStartupAction } = loadModule("renderer/companion/useVoiceAutostart.ts");
  const { CapturePolicy } = loadModule("main/capture-policy.ts");
  const startup = { engineStatus: "ready", enabled: false, deviceId: "", checking: false,
    autoOpening: false, busy: false, autoEnabled: false };
  const attempts = { microphone: false, conversation: false };
  assert.equal(nextVoiceStartupAction({ ...startup, engineStatus: "starting" }, attempts, false), undefined);
  assert.equal(nextVoiceStartupAction(startup, attempts, false), "microphone");
  attempts.microphone = true;
  assert.equal(nextVoiceStartupAction(startup, attempts, false), undefined);
  const withMicrophone = { ...startup, enabled: true, deviceId: "default" };
  assert.equal(nextVoiceStartupAction(withMicrophone, attempts, true), undefined);
  assert.equal(nextVoiceStartupAction(withMicrophone, attempts, false), "conversation");
  attempts.conversation = true;
  assert.equal(nextVoiceStartupAction(withMicrophone, attempts, false), undefined);
  const privacy = new CapturePolicy();
  assert.throws(() => privacy.setGrant("microphone", true), /paused/);
  privacy.resume();
  privacy.setGrant("microphone", true);
  assert.equal(privacy.canCapture("game"), false);
  privacy.pause();
  assert.equal(privacy.canCapture("microphone"), false);
  assert.throws(() => privacy.setGrant("microphone", true), /paused/);
  global.WebSocket = Socket;
  const { RealtimeConnection } = loadModule("transport/realtime.ts");
  const { waitForAudioDelivery } = loadModule("renderer/audio/speech-audio.ts");
  const { connectSpeechOutput, setSpeechVolume } = loadModule("renderer/audio/speech-volume.ts");
  const gain = { gain: { value: 1 }, connect() {} };
  let stateChanged;
  const context = { state: "running", createGain: () => gain,
    addEventListener: (_event, listener) => { stateChanged = listener; }, removeEventListener() {} };
  setSpeechVolume(0.65);
  connectSpeechOutput({ connect() {} }, context);
  assert.equal(gain.gain.value, 0.65);
  setSpeechVolume(0);
  assert.equal(gain.gain.value, 0);
  setSpeechVolume(0.65);
  assert.equal(gain.gain.value, 0.65);
  context.state = "closed";
  stateChanged();
  setSpeechVolume(0);
  assert.equal(gain.gain.value, 0.65);
  const pushed = [];
  const transcripts = [];
  const connection = new RealtimeConnection("http://localhost", "test", "test", () => {}, event => transcripts.push(event),
    (event) => pushed.push(event));
  const socket = Socket.active;
  socket.receive(JSON.stringify({ type: "ready", asr_available: true, reply_stream: true }));
  assert.equal(await connection.ready, true);

  const id = "11111111-2222-3333-4444-555555555555";
  const signal = new AbortController();
  const delivery = waitForAudioDelivery(signal.signal);
  connection.start(id, "");
  const burst = Array.from({ length: 360 }, () => new ArrayBuffer(640));
  connection.audio(id, burst);
  assert.equal(Buffer.from(socket.sent.at(-1)).readUInt32BE(17), 359);
  const result = connection.finish(id, false, 1);
  assert.equal(JSON.parse(socket.sent.at(-1)).frames, 360);
  socket.receive(JSON.stringify({ type: "transcript_partial", turn_id: id, text: "临时" }));
  socket.receive(JSON.stringify({ type: "transcript_final", turn_id: id, text: "最终" }));
  assert.deepEqual(transcripts, [{ turnId: id, text: "最终" }]);
  for (const sequence of [0, 1]) {
    socket.receive(JSON.stringify({
      type: "speech_caption", turn_id: id, sequence, text: ["第一句", "第二句"][sequence],
    }));
    const message = new ArrayBuffer(23);
    const bytes = Buffer.from(message);
    bytes[0] = 4;
    Buffer.from(id.replaceAll("-", ""), "hex").copy(bytes, 1);
    bytes.writeUInt32BE(sequence, 17);
    socket.receive(message);
  }
  socket.receive(JSON.stringify({ type: "turn_result", turn_id: id, answer: "完成。" }));
  assert.equal((await result).streamedSpeech, true);
  assert.deepEqual(pushed.map(event => event.kind), ["pcm", "pcm", "speech_end"]);
  assert.deepEqual(pushed.map(event => event.caption), ["第一句", "第二句", undefined]);

  // The IPC method result can be consumed before the separately delivered push events.
  let drained = false;
  const playback = delivery.delivered.then(() => { drained = true; });
  assert.equal(pushed.shift().kind, "pcm");
  await Promise.resolve();
  assert.equal(drained, false);
  assert.equal(pushed.shift().kind, "pcm");
  assert.equal(pushed.shift().kind, "speech_end");
  delivery.complete();
  await playback;
  assert.equal(drained, true);

  const interrupted = waitForAudioDelivery(signal.signal);
  signal.abort();
  await interrupted.delivered;

  connection.start(id, "", true);
  assert.equal(JSON.parse(socket.sent.at(-1)).game_context, true);
  const world = { capture_id: id, captured_at: 1_000, source: "local_ocr", current: { status: "unknown" }, recent: [] };
  const sealed = connection.finish(id, true, 1, world);
  assert.equal(JSON.parse(socket.sent.at(-1)).type, "finish");
  assert.equal(JSON.parse(socket.sent.at(-1)).has_image, true);
  assert.deepEqual(JSON.parse(socket.sent.at(-1)).world, world);
  connection.image(id, new ArrayBuffer(1));
  assert.equal(socket.sent.at(-1)[0], 2);
  const sends = socket.sent.length;
  connection.image(id, new ArrayBuffer(1));
  assert.equal(socket.sent.length, sends);
  connection.cancelGameTurn();
  assert.ok((await sealed).warning);
  connection.image(id, new ArrayBuffer(1));
  assert.equal(JSON.parse(socket.sent.at(-1)).type, "cancel");

  const beforeText = socket.sent.length;
  const typed = connection.text(id, "文字输入", true, world);
  assert.deepEqual(JSON.parse(socket.sent[beforeText]), {
    type: "text", turn_id: id, text: "文字输入", has_image: true, world,
  });
  assert.equal(socket.sent.length, beforeText + 1);
  connection.image(id, new ArrayBuffer(1));
  assert.equal(socket.sent.at(-1)[0], 2);
  socket.receive(JSON.stringify({ type: "answer_delta", turn_id: id, text: "文字回复" }));
  const pcm = new ArrayBuffer(23);
  const pcmBytes = Buffer.from(pcm);
  pcmBytes[0] = 4;
  Buffer.from(id.replaceAll("-", ""), "hex").copy(pcmBytes, 1);
  socket.receive(pcm);
  socket.receive(JSON.stringify({ type: "turn_result", turn_id: id, answer: "文字回复" }));
  assert.equal((await typed).answer, "文字回复");
  assert.deepEqual(pushed.splice(0).map(event => event.kind), ["text", "pcm", "speech_end"]);
  const abandoned = connection.text(id, "中断这轮", false);
  connection.cancel(id);
  socket.receive(pcm);
  assert.ok((await abandoned).warning);
  assert.equal(pushed.length, 0);

  connection.start(id, "");
  const voiceSends = socket.sent.length;
  connection.cancelGameTurn();
  assert.equal(socket.sent.length, voiceSends);
  const disconnected = connection.finish(id, true, 1);
  connection.close();
  assert.ok((await disconnected).warning);

  const { VoiceActivityDetector } = loadModule("renderer/audio/vad.ts");
  const voice = new Int16Array(320).fill(6000).buffer;
  const silence = new ArrayBuffer(640);
  for (const [threshold, expectedMs] of [[undefined, 500], [640, 640]]) {
    const vad = new VoiceActivityDetector();
    for (let frame = 0; frame < 8; frame++) vad.accept(voice, false, threshold);
    for (let frame = 0; frame < expectedMs / 20 - 1; frame++) {
      assert.equal(vad.accept(silence, false, threshold).kind, "chunk");
    }
    const end = vad.accept(silence, false, threshold);
    assert.equal(end.kind, "end");
    assert.equal(end.trailingMs, expectedMs);
    assert.equal(end.frames.length, 14);
  }
  const standard = new VoiceActivityDetector();
  for (let frame = 0; frame < 8; frame++) standard.accept(voice, false, 640);
  for (let frame = 0; frame < 29; frame++) assert.equal(standard.accept(silence, false, 640).kind, "chunk");
  assert.equal(standard.accept(voice, false, 640).kind, "chunk");

  const pcmAtRms = (rms) => {
    const magnitude = Math.round(rms * 32768);
    return Int16Array.from({ length: 320 }, (_, i) => i % 2 ? magnitude : -magnitude).buffer;
  };
  const quiet = pcmAtRms(0.016);
  const clear = pcmAtRms(0.031);
  for (const speaking of [false, true]) {
    const vad = new VoiceActivityDetector();
    const soft = pcmAtRms(0.006);
    for (let i=0;i<30;i++) vad.accept(silence, speaking);
    vad.accept(soft, speaking);
    for (let i=0;i<14;i++) vad.accept(silence, speaking);
    let start;
    for (let i=0;i<(speaking ? 8 : 5);i++) start=vad.accept(clear, speaking);
    assert.equal(start.kind, "start");
    assert.equal(start.frames.length, 25);
    assert.ok(start.frames.includes(soft), "soft initial sound retained across confirmation");
    vad.reset();
    for (let i=0;i<5;i++) start=vad.accept(clear);
    assert.ok(!start.frames.includes(soft));
  }
  const ordinary = new VoiceActivityDetector();
  for (let frame = 0; frame < 8; frame++) assert.equal(ordinary.accept(pcmAtRms(0.013)), undefined);
  for (let frame = 0; frame < 4; frame++) assert.equal(ordinary.accept(quiet), undefined);
  assert.equal(ordinary.accept(quiet).kind, "start", "ordinary opening still accepts 100 ms of quiet speech");

  const interruption = new VoiceActivityDetector();
  for (let frame = 0; frame < 2; frame++) assert.equal(interruption.accept(quiet), undefined);
  for (let frame = 0; frame < 50; frame++) {
    assert.equal(interruption.accept(quiet, true), undefined, "quiet audio must not cancel playback");
  }
  const softerSpeech = new VoiceActivityDetector();
  const normal = pcmAtRms(0.019);
  for (let frame = 0; frame < 9; frame++) assert.equal(softerSpeech.accept(normal, true), undefined);
  assert.equal(softerSpeech.accept(normal, true), undefined, "0.019 RMS cannot interrupt");
  const opening = pcmAtRms(0.025);
  for (let frame = 0; frame < 7; frame++) assert.equal(interruption.accept(clear, true), undefined);
  assert.equal(interruption.accept(quiet, true), undefined, "quiet audio breaks the onset streak");
  assert.equal(interruption.accept(opening, true), undefined);
  for (let frame = 0; frame < 6; frame++) assert.equal(interruption.accept(clear, true), undefined);
  const bargeIn = interruption.accept(clear, true);
  assert.equal(bargeIn.kind, "start", "clear speech still interrupts after 160 ms");
  assert.ok(bargeIn.frames.includes(opening), "the new turn retains its opening audio");
  const quietTail = pcmAtRms(0.009);
  for (let frame = 0; frame < 24; frame++) {
    assert.equal(interruption.accept(silence).kind, "chunk");
  }
  assert.equal(interruption.accept(quietTail).kind, "chunk", "ongoing speech keeps its existing threshold");
  for (let frame = 0; frame < 24; frame++) assert.equal(interruption.accept(silence).kind, "chunk");
  const afterInterruption = interruption.accept(silence);
  assert.equal(afterInterruption.kind, "end");
  assert.ok(afterInterruption.frames.includes(quietTail));

  const switching = new VoiceActivityDetector();
  for (let frame = 0; frame < 2; frame++) assert.equal(switching.accept(clear), undefined);
  for (let frame = 0; frame < 7; frame++) {
    assert.equal(switching.accept(clear, true), undefined, "ordinary frames cannot count toward an interruption");
  }
  assert.equal(switching.accept(clear, true).kind, "start");

  const noisyRoom = new VoiceActivityDetector();
  const ambience = pcmAtRms(0.011);
  const louderSpeech = pcmAtRms(0.090);
  for (let frame = 0; frame < 100; frame++) assert.equal(noisyRoom.accept(ambience, true), undefined);
  for (let frame = 0; frame < 6; frame++) {
    assert.equal(noisyRoom.accept(clear, true), undefined, "adaptive threshold can exceed the fixed floor");
  }
  for (let frame = 0; frame < 7; frame++) assert.equal(noisyRoom.accept(louderSpeech, true), undefined);
  assert.equal(noisyRoom.accept(louderSpeech, true).kind, "start");
  console.log("PCM delivery, delayed image, cancellation, final transcript, VAD and barge-in tests passed.");
}

main().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
