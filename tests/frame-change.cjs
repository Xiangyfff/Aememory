const assert = require("node:assert/strict");

const { join } = require("node:path");

const { buildSync } = require("../apps/desktop/node_modules/esbuild");

const build = buildSync({
  entryPoints: [join(__dirname, "../apps/desktop/src/renderer/vision/frame-change.ts")],
  bundle: true,
  format: "cjs",
  write: false,
});
const detectorModule = { exports: {} };
new Function("module", "exports", build.outputFiles[0].text)(detectorModule, detectorModule.exports);
const { FrameChangeDetector } = detectorModule.exports;

// 用合成像素测试变化检测，不依赖游戏截图或 Electron 窗口。
function pixels(value, width = 16) {
  return { width, height: 9, data: new Uint8ClampedArray(width * 9 * 4).fill(value) };
}
const detector = new FrameChangeDetector();
const original = pixels(0);
const minor = pixels(0);
minor.data.fill(255, 0, 4 * 8);
assert.equal(detector.accept(original), "initial");
assert.equal(detector.accept(minor), "unchanged");
assert.equal(detector.accept(pixels(128)), "pending");
assert.equal(detector.accept(original), "unchanged");
assert.equal(detector.accept(pixels(128)), "pending");
assert.equal(detector.accept(pixels(240)), "pending");
assert.equal(detector.accept(pixels(242)), "changed");
assert.equal(detector.accept(pixels(242)), "unchanged");
assert.equal(detector.accept(pixels(242, 32)), "initial");
detector.reset();
assert.equal(detector.accept(original), "initial");
console.log("Frame change, transient, stable page and reset passed.");
