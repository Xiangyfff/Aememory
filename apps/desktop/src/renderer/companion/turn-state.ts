import type { waitForAudioDelivery } from "../audio/speech-audio";
import type { SpeechPlayback } from "../audio/speech-player";
import type { WorldSnapshot } from "../vision/world-state";
import type { DiagnosticMetric, Fault } from "../../transport/protocol";

export type Recording = SpeechPlayback & {
  id: string;
  startedAt: number;
  releasedAt?: number;
  sealedAt?: number;
  textRecorded?: boolean;
  firstReplyRecorded?: boolean;
  audioDelivery?: ReturnType<typeof waitForAudioDelivery>;
  metrics: DiagnosticMetric[];
  fault: Fault;
  controller: AbortController;
  source: "auto" | "proactive" | "text";
  topicId?: string;
  proactiveScene?: string;
  gameTurn: boolean;
  timer?: number;
  finishing?: boolean;
  cancelled?: boolean;
  limitReached?: boolean;
  sessionId?: string | null;
  captureSessionId?: string | null;
  image?: Promise<Blob | null>;
  world?: WorldSnapshot;
};
