const assert = require("node:assert/strict");
const { join } = require("node:path");
const { buildSync } = require("../apps/desktop/node_modules/esbuild");

function load(file) {
  const build = buildSync({
    entryPoints: [join(__dirname, "../apps/desktop/src", file)], bundle: true, format: "cjs", write: false,
  });
  const bundle = { exports: {} };
  new Function("module", "exports", build.outputFiles[0].text)(bundle, bundle.exports);
  return bundle.exports;
}
const { isFreshSceneFrame, recordSceneEvent } = load("renderer/vision/scene-events.ts");
const { WorldState } = load("renderer/vision/world-state.ts");

let events = recordSceneEvent([], "map", 1_000);
assert.deepEqual(events, [{ scene: "map", capturedAt: 1_000 }]);
assert.strictEqual(recordSceneEvent(events, "map", 2_000), events);
assert.strictEqual(recordSceneEvent(events, "unknown", 2_000), events);
assert.strictEqual(recordSceneEvent(events, "terminal", 900), events);
events = recordSceneEvent(events, "terminal", 3_000);
events = recordSceneEvent(events, "map", 4_000);
assert.deepEqual(events.map(event => event.scene), ["map", "terminal", "map"]);
for (let i = 5; i <= 20; i++) events = recordSceneEvent(events, i % 2 ? "terminal" : "map", i * 1_000);
assert.equal(events.length, 8);
assert.equal(events.at(-1).capturedAt, 13_000);
assert.deepEqual(recordSceneEvent([], "map", 21_000), [{ scene: "map", capturedAt: 21_000 }]);

assert.equal(isFreshSceneFrame(1_000, 1_000), true);
assert.equal(isFreshSceneFrame(1_000, 6_000), true);
assert.equal(isFreshSceneFrame(1_000, 6_001), false);
assert.equal(isFreshSceneFrame(1_000, 999), false);

const world = new WorldState();
world.observe("terminal", 1_000, 1_000);
world.verify(160_000);
assert.equal(world.snapshot("first", 160_000).current.verified_at, 160_000);
world.invalidate("recognizing");
assert.equal(world.snapshot("first", 160_001).current.status, "recognizing");
world.observe("map", 162_000, 162_000);
const map = world.snapshot("first", 162_000);
assert.equal(map.current.scene, "map");
assert.deepEqual(map.recent.map(event => event.scene), ["map", "terminal"]);
assert.equal(map.recent[1].last_seen_at, 160_000);
assert.equal(world.snapshot("first", 167_001).current.status, "unavailable");
world.observe("unknown", 168_000, 168_000);
assert.equal(world.snapshot("first", 168_000).current.status, "unknown");
world.invalidate();
assert.equal(world.snapshot("first", 169_000).recent.length, 2);
assert.equal(world.snapshot("first", 290_000).recent.length, 0);
world.reset();
assert.equal(world.snapshot("second", 169_100).recent.length, 0);
world.observe("overworld", 170_000, 170_000);
world.observe("inventory", 171_000, 171_000, "武器");
world.observe("inventory", 172_000, 172_000, "道具");
const inventory = world.snapshot("second", 172_000);
assert.equal(inventory.current.category, "道具");
assert.equal(inventory.recent[0].observed_at, 171_000);
assert.equal(inventory.recent[0].last_seen_at, 172_000);
assert.deepEqual(inventory.recent.map(event => event.scene), ["inventory", "overworld"]);
console.log("Scene event order, stable verification, unknown and unavailable state, history expiry and capture reset passed.");
