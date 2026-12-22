import { build } from "esbuild";
import { pathToFileURL } from "node:url";
import { fileURLToPath } from "node:url";
import { dirname, resolve } from "node:path";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const outfile = resolve(root, "tmp/turn-machine.mjs");

await build({
  entryPoints: [resolve(root, "src/renderer/companion/turn-machine.ts")],
  bundle: true,
  format: "esm",
  platform: "node",
  outfile,
  logLevel: "silent",
});

const { initialTurnState, reduceTurn, displayPhase } = await import(pathToFileURL(outfile).href);

let passed = 0;
const failures = [];

function step(state, event) {
  return reduceTurn(state, event);
}

function expect(label, actual, expected) {
  const ok = JSON.stringify(actual) === JSON.stringify(expected);
  if (ok) {
    passed += 1;
  } else {
    failures.push(`${label}: expected ${JSON.stringify(expected)}, got ${JSON.stringify(actual)}`);
  }
}

// 1. 正常一条链
let s = initialTurnState;
s = step(s, { type: "start", turnId: "t1", source: "auto" });
expect("start → recording", s.phase, "recording");
s = step(s, { type: "seal", releasedAt: 1 });
expect("seal → submitting", s.phase, "submitting");
s = step(s, { type: "submitted", frames: 3 });
expect("submitted → waiting", s.phase, "waiting");
s = step(s, { type: "reply", streamed: true });
expect("streamed reply → playing", s.phase, "playing");
s = step(s, { type: "finished" });
expect("finished → idle", s.phase, "idle");

// 2. 打断后迟到的回答被吞掉并计数
s = step(initialTurnState, { type: "start", turnId: "t2", source: "auto" });
s = step(s, { type: "seal", releasedAt: 1 });
s = step(s, { type: "submitted", frames: 1 });
s = step(s, { type: "cancel", reason: "barge-in" });
expect("cancel → idle", s.phase, "idle");
const before = s.stale;
s = step(s, { type: "reply", streamed: true });
expect("late reply ignored", s.phase, "idle");
expect("late reply counts as stale", s.stale, before + 1);

// 3. 整段语音：先合成再播
s = step(initialTurnState, { type: "start", turnId: "t3", source: "auto" });
s = step(s, { type: "seal", releasedAt: 1 });
s = step(s, { type: "submitted", frames: 1 });
s = step(s, { type: "reply", streamed: false });
expect("buffered reply → waiting", s.phase, "waiting");
s = step(s, { type: "speechStarted" });
expect("speechStarted → playing", s.phase, "playing");

// 4. 播报失败是终态，finished 不再回 idle
s = step(initialTurnState, { type: "start", turnId: "t4", source: "auto" });
s = step(s, { type: "seal", releasedAt: 1 });
s = step(s, { type: "submitted", frames: 1 });
s = step(s, { type: "failed", error: "timeout" });
expect("failed stays failed", s.phase, "failed");
const failedStale = s.stale;
s = step(s, { type: "finished" });
expect("finished ignored while failed", s.phase, "failed");
expect("finished while failed counts as stale", s.stale, failedStale + 1);

// 5. 录音中重复 start 被忽略
s = step(initialTurnState, { type: "start", turnId: "t5", source: "auto" });
const recordingStale = s.stale;
s = step(s, { type: "start", turnId: "t6", source: "auto" });
expect("double start ignored", s.turnId, "t5");
expect("double start counts as stale", s.stale, recordingStale + 1);

// 6. 主动交流直接进入等待
s = step(initialTurnState, { type: "start", turnId: "t7", source: "proactive" });
expect("proactive start → waiting", s.phase, "waiting");

// 7. 界面相位映射
expect("recording displays recording", displayPhase({ ...initialTurnState, phase: "recording" }), "recording");
expect("waiting displays thinking", displayPhase({ ...initialTurnState, phase: "waiting" }), "thinking");
expect("failed displays idle", displayPhase({ ...initialTurnState, phase: "failed" }), "idle");

if (failures.length) {
  console.error(`turn machine: ${failures.length} failed, ${passed} passed`);
  for (const failure of failures) console.error(`  - ${failure}`);
  process.exit(1);
}
console.log(`turn machine: ${passed} assertions passed`);
