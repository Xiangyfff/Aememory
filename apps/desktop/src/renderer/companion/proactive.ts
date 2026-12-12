import { proactiveScenes, type GameScene, type ProactiveScene, type ProactiveTrigger } from "../../transport/protocol";
import type { SceneEvent } from "../vision/scene-events";

const idleDelay = 5_000;
const cooldown = 90_000;
const maxSceneAge = 12_000;

function canTrigger(scene: GameScene): scene is ProactiveScene {
  return proactiveScenes.some(candidate => candidate === scene);
}

export class ProactiveGate {
  private sessionId: string | null = null;
  private enabledAt = 0;
  private idleSince: number | null = null;
  private lastScene: SceneEvent | undefined;
  private pendingScene: (SceneEvent & { scene: ProactiveScene }) | undefined;
  private offeredTopic = false;
  private offeredRecall = false;
  private nextAllowed = 0;

  reset(now: number) {
    this.enabledAt = now;
    this.idleSince = null;
    this.pendingScene = undefined;
  }

  poll(now: number, id: string | null, idle: boolean, scene: SceneEvent | undefined, topic: string | undefined): ProactiveTrigger | undefined {
    if (id !== this.sessionId) {
      this.sessionId = id;
      this.lastScene = undefined;
      this.offeredTopic = false;
      this.offeredRecall = false;
      this.reset(now);
    }
    if (!idle || !id) {
      this.idleSince = null;
      this.pendingScene = undefined;
    } else {
      this.idleSince ??= now;
    }
    if (!scene) this.pendingScene = undefined;
    if (scene && (scene.capturedAt !== this.lastScene?.capturedAt || scene.scene !== this.lastScene.scene)) {
      this.lastScene = scene;
      this.pendingScene = idle && now >= this.nextAllowed && scene.capturedAt >= this.enabledAt && canTrigger(scene.scene)
        ? { ...scene, scene: scene.scene } : undefined;
    }
    if (this.idleSince === null || now - this.idleSince < idleDelay || now < this.nextAllowed) return;
    if (this.pendingScene && now - this.pendingScene.capturedAt <= maxSceneAge) {
      const scene = this.pendingScene.scene;
      this.pendingScene = undefined;
      this.nextAllowed = now + cooldown;
      return { kind: "scene", scene };
    }
    this.pendingScene = undefined;
    if (topic && !this.offeredTopic) {
      this.offeredTopic = true;
      this.nextAllowed = now + cooldown;
      return { kind: "topic", id: topic };
    }
    // 回顾优先级最低：没有游戏画面话题、没有待续话题时，每场会话试一次
    if (!this.offeredRecall) {
      this.offeredRecall = true;
      this.nextAllowed = now + cooldown;
      return { kind: "recall" };
    }
  }
}
