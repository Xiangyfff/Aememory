import type { GameScene, SceneCategory } from "../../transport/protocol";
import { isFreshSceneFrame, recordSceneEvent, type SceneEvent } from "./scene-events";

type KnownScene = SceneEvent["scene"];
type Observation =
  | { status: "confirmed"; scene: KnownScene; category?: SceneCategory; observed_at: number; verified_at: number }
  | { status: "recognizing" | "unknown" | "unavailable" };

export type WorldSnapshot = {
  capture_id: string;
  source: "local_vision";
  captured_at: number;
  current: Observation;
  recent: { scene: KnownScene; observed_at: number; last_seen_at: number }[];
};

const recentWindowMs = 120_000;

export class WorldState {
  private current: Observation = { status: "unavailable" };
  private events: SceneEvent[] = [];

  invalidate(status: "recognizing" | "unavailable" = "unavailable") {
    this.current = { status };
  }

  reset() {
    this.invalidate();
    this.events = [];
  }

  observe(scene: GameScene, observedAt: number, verifiedAt: number, category?: SceneCategory) {
    if (scene === "unknown") {
      this.current = { status: "unknown" };
    } else {
      this.events = recordSceneEvent(this.events, scene, observedAt);
      this.current = { status: "confirmed", scene, ...(category ? { category } : {}),
        observed_at: observedAt, verified_at: observedAt };
      this.verify(verifiedAt);
    }
    return this.events;
  }

  verify(capturedAt: number) {
    if (this.current.status !== "confirmed" || capturedAt < this.current.verified_at) return;
    this.current = { ...this.current, verified_at: capturedAt };
    const [latest, ...rest] = this.events;
    if (latest?.scene === this.current.scene) this.events = [{ ...latest, lastSeenAt: capturedAt }, ...rest];
  }

  snapshot(captureId: string, now: number): WorldSnapshot {
    const current = this.current.status === "confirmed" && !isFreshSceneFrame(this.current.verified_at, now)
      ? { status: "unavailable" } as const : this.current;
    return {
      capture_id: captureId,
      source: "local_vision",
      captured_at: now,
      current,
      recent: this.events.map(event => ({ scene: event.scene, observed_at: event.capturedAt,
        last_seen_at: event.lastSeenAt ?? event.capturedAt }))
        .filter(event => now >= event.last_seen_at && now - event.last_seen_at <= recentWindowMs),
    };
  }
}
