import type { WorldSnapshot } from "../renderer/vision/world-state";

export type EngineStatus = "starting" | "ready" | "failed";
export type CaptureFailure = "permission" | "enumeration" | "missing" | "multiple" | "unavailable" | "focus";
export type Fault = "" | "asr_timeout" | "vision_error" | "tts_error";
export const speechRequestTimeoutMs = 155_000;
export const proactiveScenes = ["map", "terminal", "character-event-convene"] as const;
export type ProactiveScene = typeof proactiveScenes[number];
export type GameScene = ProactiveScene | "weapon-event-convene" | "inventory" | "character" | "shop" | "activities" | "overworld" | "unknown";
export type SceneCategory = "武器" | "饰品" | "推荐活动" | "周期活动" | "常驻活动";
export type SceneRecognition =
  | { status: "ready"; scene: GameScene; category?: SceneCategory }
  | { status: "language-unavailable" | "failed" };
export type RealtimeTranscript = { turnId: string; text: string };
export type RealtimeReply =
  | { turnId: string; kind: "text"; text: string }
  | { turnId: string; kind: "final" | "speech_end" }
  | { turnId: string; kind: "audio" | "pcm"; audio: ArrayBuffer; caption?: string };
export type DiagnosticMetric = { stage: string; ms: number; error?: string };
export type RagMemoryEvent = { summary: string; event_time: string };
export type RagMemory = {
  memory_id: string; kind: string; subject: string; content: string; status: string; events: RagMemoryEvent[];
};
export type RagHistoryTurn = { role: string; content: string; ts: string };
export type RagHistoryEvent = {
  event_id: string; title: string; summary: string; event_time: string; status: string;
};
export type RagHistory = { turns: RagHistoryTurn[]; events: RagHistoryEvent[] };
export type KnowledgeSource = { title: string; url: string; version: string; revision?: string };
export type ProactiveTrigger =
  | { kind: "scene"; scene: ProactiveScene }
  | { kind: "topic"; id: string }
  | { kind: "recall" };
export type ProactiveSpeech = { audio?: ArrayBuffer; text?: string; metrics: DiagnosticMetric[] };
export type TurnResult = {
  transcript?: string;
  answer?: string | null;
  warning?: string | null;
  reply_mode?: "text" | "image" | null;
  visual_evidence?: "current_scene" | "recent_scene" | "past_detail_unavailable" | "map_ocr" | "image" | null;
  sources?: KnowledgeSource[] | null;
  memory_matches?: number;
  streamedSpeech?: boolean;
  speechWarning?: string | null;
  metrics?: DiagnosticMetric[];
};

export interface CompanionBridge {
  ragMemories(): Promise<{ items: RagMemory[] }>;
  clearRagMemories(): Promise<boolean>;
  forgetRagMemory(memoryId: string): Promise<{ ok: boolean }>;
  ragHistory(): Promise<RagHistory>;
  openKnowledgeSource(url: string): Promise<void>;
  getEngineStatus(): Promise<EngineStatus>;
  restartEngine(): Promise<void>;
  setCaptureEnabled(enabled: boolean): Promise<void>;
  onCapturePauseRequested(listener: () => void): () => void;
  onCaptureResumeRequested(listener: () => void): () => void;
  showCaptureSetup(): void;
  publishVoiceStatus(status: VoiceStartupStatus): void;
  publishCaption(event: "show" | "finish" | "clear", text?: string): void;
  publishAvatarState(state: "idle" | "listening" | "thinking" | "interrupted" | "error" | "mouth-open" | "mouth-closed"): void;
  onAvatarSpeaking(listener: (speaking: boolean) => void): () => void;
  onSettingsVisibility(listener: (visible: boolean) => void): () => void;
  settingsVisible(): Promise<boolean>;
  avatarPreferences(update?: Partial<AvatarPreferences>): Promise<AvatarPreferences>;
  onAvatarPreferences(listener: (preferences: AvatarPreferences) => void): () => void;
  setCaptureGrant(kind: "microphone" | "game", enabled: boolean): Promise<void>;
  captureFailure(): Promise<CaptureFailure | undefined>;
  onCaptureLost(listener: () => void): () => void;
  onCapturedGameFocus(listener: (focused: boolean) => void): () => void;
  recognizeScene(sessionId: string, titleRegions: ArrayBuffer[], inventoryFilter: boolean): Promise<SceneRecognition>;
  cancelSceneRecognition(sessionId: string): void;
  startConversation(voice?: boolean): Promise<string>;
  closeConversation(sessionId: string): Promise<void>;
  cancelTurn(sessionId: string, turnId: string): Promise<void>;
  openRealtime(sessionId: string): Promise<boolean>;
  closeRealtime(sessionId: string): Promise<void>;
  onRealtimeClosed(listener: () => void): () => void;
  onRealtimeTranscript(listener: (transcript: RealtimeTranscript) => void): () => void;
  onRealtimeReply(listener: (reply: RealtimeReply) => void): () => void;
  startRealtimeTurn(sessionId: string, turnId: string, fault: Fault, gameContext: boolean): void;
  sendRealtimeAudio(sessionId: string, turnId: string, frames: ArrayBuffer[]): void;
  cancelRealtimeTurn(sessionId: string, turnId: string): void;
  finishRealtimeTurn(sessionId: string, turnId: string, hasImage: boolean, keepFrames: number, world?: WorldSnapshot): Promise<TurnResult>;
  sendRealtimeImage(sessionId: string, turnId: string, image: ArrayBuffer | null): void;
  speakRealtimeTurn(sessionId: string, turnId: string, fault: Fault): Promise<{ audio?: ArrayBuffer; metrics: DiagnosticMetric[] }>;
  speakProactive(sessionId: string, turnId: string, trigger: ProactiveTrigger): Promise<ProactiveSpeech>;
  confirmProactivePlayback(sessionId: string, turnId: string): void;
  faultSimulationEnabled(): Promise<boolean>;
  recordMetric(turnId: string, metric: DiagnosticMetric): void;
}

export type AvatarPreferences = {
  subtitles: boolean;
  muted: boolean;
  volume: number;
  opacity: number;
  motion: boolean;
};

export type VoiceStartupStatus = "consent" | "paused" | "starting" | "listening" | "attention" | "idle";
