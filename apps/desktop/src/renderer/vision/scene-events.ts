import type { GameScene } from "../../transport/protocol";

export type SceneEvent = {
  scene: Exclude<GameScene, "unknown">;
  capturedAt: number;
  lastSeenAt?: number;
};

const sceneEventLimit = 8;
const maxFrameAgeMs = 5_000;

export function isFreshSceneFrame(capturedAt: number, now: number): boolean {
  return now >= capturedAt && now - capturedAt <= maxFrameAgeMs;
}

export function recordSceneEvent(events: SceneEvent[], scene: GameScene, capturedAt: number): SceneEvent[] {
  const previous = events[0];
  if (scene === "unknown" || previous?.scene === scene ||
      (previous && capturedAt < previous.capturedAt)) return events;
  return [{ scene, capturedAt }, ...events].slice(0, sceneEventLimit);
}
