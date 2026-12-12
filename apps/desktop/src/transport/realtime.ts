import { speechRequestTimeoutMs, type Fault, type ProactiveSpeech, type ProactiveTrigger, type RealtimeReply, type RealtimeTranscript, type TurnResult } from "./protocol";
import type { WorldSnapshot } from "../renderer/vision/world-state";

import {
  authPrefix, frameBytes, headerBytes, kindImage, kindPcm, kindSpeechPcm, maxFrames,
  maxSpeechBytes, protocolName,
} from "./wire";

const protocol = protocolName;
const maxQueuedBytes = 1_200_000;

type Reply = TurnResult;
type Speech = ProactiveSpeech;
type Pending =
  | { kind: "reply"; done: (result: Reply) => void }
  | { kind: "speech"; done: (result: Speech) => void };

type LiveTurn = {
  id: string;
  sent: number;
  chunks: ArrayBuffer[];
  bytes: number;
  totalSpeechBytes: number;
  segments: number;
  nextCaption?: string;
  streamedReply: boolean;
  needsImage?: boolean;
  gameContext?: boolean;
  pending?: Pending;
  timer?: ReturnType<typeof setTimeout>;
};

export class RealtimeConnection {
  private readonly socket: WebSocket;
  private turn?: LiveTurn;
  private closing = false;
  private replyStreaming = false;
  readonly ready: Promise<boolean>;

  constructor(base: string, token: string, sessionId: string, notifyClosed: () => void,
    private readonly onTranscript: (transcript: RealtimeTranscript) => void,
    private readonly onReply: (reply: RealtimeReply) => void) {
    this.socket = new WebSocket(base.replace(/^http:/, "ws:") + "/api/v1/realtime/" + sessionId,
      [protocol, authPrefix + token]);
    this.socket.binaryType = "arraybuffer";
    this.ready = new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        reject(new Error("Realtime connection timed out"));
        this.socket.close();
      }, 5_000);
      this.socket.addEventListener("message", ({ data }) => {
        try {
          const message = JSON.parse(data);
          if (message.type !== "ready" || typeof message.asr_available !== "boolean") {
            throw new Error("Invalid realtime handshake");
          }
          clearTimeout(timer);
          this.replyStreaming = message.reply_stream === true;
          resolve(message.asr_available);
        } catch (error) {
          clearTimeout(timer);
          reject(error);
          this.socket.close();
        }
      }, { once: true });
      this.socket.addEventListener("close", () => {
        clearTimeout(timer);
        reject(new Error("Realtime connection closed"));
        const turn = this.turn;
        this.turn = undefined;
        if (turn) this.fail(turn, "本机实时连接已断开，请重试。");
        if (!this.closing) notifyClosed();
      }, { once: true });
      this.socket.addEventListener("error", () => {
        clearTimeout(timer);
        reject(new Error("Realtime connection failed"));
        this.socket.close();
      }, { once: true });
    });
    this.socket.addEventListener("message", ({ data }) => {
      try {
        this.receive(data);
      } catch {
        this.socket.close(4002, "Invalid realtime message");
      }
    });
  }

  close() {
    this.closing = true;
    this.socket.close();
  }

  drop() {
    this.socket.close();
  }

  start(id: string, fault: Fault, gameContext = false) {
    if (this.turn?.id === id) return;
    if (this.turn) this.cancel(this.turn.id);
    this.turn = { id, sent: 0, chunks: [], bytes: 0, totalSpeechBytes: 0, segments: 0,
      streamedReply: this.replyStreaming, gameContext };
    this.control("start", id, { fault, reply_stream: this.replyStreaming, game_context: gameContext });
  }

  audio(id: string, frames: ArrayBuffer[]) {
    const turn = this.turn;
    if (turn?.id !== id || turn.pending) return;
    if (turn.sent + frames.length > maxFrames ||
        frames.some(frame => !(frame instanceof ArrayBuffer) || frame.byteLength !== frameBytes)) {
      throw new Error("Invalid audio frames");
    }
    for (const frame of frames) this.media(kindPcm, id, turn.sent++, frame);
  }

  async finish(id: string, hasImage: boolean, keepFrames: number, world?: WorldSnapshot): Promise<TurnResult> {
    const turn = this.turn;
    if (turn?.id !== id || turn.pending) return { warning: "实时音频轮次已结束，请重试。" };
    return this.requestReply(turn, "finish", hasImage, { frames: turn.sent, keep_frames: keepFrames, world });
  }

  async text(id: string, text: string, hasImage: boolean, world?: WorldSnapshot): Promise<TurnResult> {
    if (this.turn || !this.replyStreaming) return { warning: "实时问答暂不可用，请重试。" };
    const turn = { id, sent: 0, chunks: [], bytes: 0, totalSpeechBytes: 0, segments: 0, streamedReply: true };
    this.turn = turn;
    return this.requestReply(turn, "text", hasImage, { text, world });
  }

  private requestReply(turn: LiveTurn, action: "finish" | "text", hasImage: boolean, fields: Record<string, unknown>): Promise<TurnResult> {
    if (hasImage) turn.gameContext = true;
    return new Promise(resolve => {
      turn.pending = { kind: "reply", done: resolve };
      turn.needsImage = hasImage;
      turn.timer = setTimeout(() => this.socket.close(), turn.streamedReply ? 200_000 : 60_000);
      try {
        this.control(action, turn.id, { ...fields, has_image: hasImage });
      } catch {
        this.socket.close();
      }
    });
  }

  image(id: string, image: ArrayBuffer | null) {
    const turn = this.turn;
    if (turn?.id !== id || turn.pending?.kind !== "reply" || !turn.needsImage) return;
    turn.needsImage = false;
    if (image) this.media(kindImage, id, 0, image);
    else this.control("image_unavailable", id);
  }

  async speak(id: string, fault: Fault): Promise<Speech> {
    return this.requestSpeech(id, "speak", { fault });
  }

  async proactive(id: string, trigger: ProactiveTrigger): Promise<Speech> {
    if (this.turn) return { metrics: [] };
    this.turn = { id, sent: 0, chunks: [], bytes: 0, totalSpeechBytes: 0, segments: 0, streamedReply: false,
      gameContext: trigger.kind === "scene" };
    return this.requestSpeech(id, "proactive", { trigger });
  }

  proactivePlayed(id: string) {
    this.control("proactive_played", id);
  }

  private async requestSpeech(id: string, action: string, fields: Record<string, unknown>): Promise<Speech> {
    const turn = this.turn;
    if (turn?.id !== id || turn.pending) return { metrics: [] };
    return new Promise(resolve => {
      turn.pending = { kind: "speech", done: resolve };
      turn.timer = setTimeout(() => this.socket.close(), action === "speak" ? speechRequestTimeoutMs : 32_000);
      try {
        this.control(action, id, fields);
      } catch {
        this.socket.close();
      }
    });
  }

  cancel(id: string) {
    const turn = this.turn;
    if (turn?.id !== id) return;
    this.turn = undefined;
    this.fail(turn, "本轮已中断。");
    this.control("cancel", id);
  }

  cancelGameTurn() {
    if (this.turn?.gameContext) this.cancel(this.turn.id);
  }

  private control(type: string, id: string, fields: Record<string, unknown> = {}) {
    this.send(JSON.stringify({ type, turn_id: id, ...fields }));
  }

  private media(kind: number, id: string, sequence: number, data: ArrayBuffer) {
    const header = Buffer.alloc(headerBytes);
    header[0] = kind;
    Buffer.from(id.replaceAll("-", ""), "hex").copy(header, 1);
    header.writeUInt32BE(sequence, 17);
    this.send(Buffer.concat([header, Buffer.from(data)]));
  }

  private send(data: string | Uint8Array<ArrayBuffer>) {
    const size = typeof data === "string" ? Buffer.byteLength(data) : data.byteLength;
    if (this.socket.readyState !== WebSocket.OPEN || this.socket.bufferedAmount + size > maxQueuedBytes) {
      throw new Error("Realtime socket unavailable or buffer full");
    }
    this.socket.send(data);
  }

  private fail(turn: LiveTurn, warning: string) {
    clearTimeout(turn.timer);
    if (turn.pending?.kind === "reply") turn.pending.done({ warning });
    else if (turn.pending?.kind === "speech") turn.pending.done({ metrics: [] });
  }

  private takeSpeech(turn: LiveTurn): ArrayBuffer | undefined {
    if (!turn.bytes) return;
    const bytes = new Uint8Array(turn.bytes);
    let offset = 0;
    for (const chunk of turn.chunks) {
      bytes.set(new Uint8Array(chunk), offset);
      offset += chunk.byteLength;
    }
    turn.chunks = [];
    turn.bytes = 0;
    return bytes.buffer;
  }

  private receive(data: string | ArrayBuffer) {
    const turn = this.turn;
    if (!turn) return;
    if (typeof data !== "string") {
      const frame = Buffer.from(data);
      if (frame.length <= headerBytes || (frame[0] !== 3 && frame[0] !== 4)) throw new Error("Invalid speech frame");
      const expectedId = turn.id.replaceAll("-", "");
      if (frame.subarray(1, 17).toString("hex") !== expectedId) return;
      const receivingSpeech = turn.pending?.kind === "speech" || (turn.streamedReply && turn.pending?.kind === "reply");
      if (frame[0] === kindSpeechPcm) {
        const bytes = frame.length - headerBytes;
        turn.totalSpeechBytes += bytes;
        if (!turn.streamedReply || turn.pending?.kind !== "reply" || bytes % 2 ||
          frame.readUInt32BE(17) !== turn.segments++ || turn.totalSpeechBytes > maxSpeechBytes) {
          throw new Error("Invalid PCM stream");
        }
        const caption = turn.nextCaption;
        turn.nextCaption = undefined;
        this.onReply({ turnId: turn.id, kind: "pcm", audio: data.slice(headerBytes), ...(caption ? { caption } : {}) });
        return;
      }
      if (!receivingSpeech || frame.readUInt32BE(17) !== turn.chunks.length) {
        throw new Error("Unexpected speech order");
      }
      turn.bytes += frame.length - headerBytes;
      turn.totalSpeechBytes += frame.length - headerBytes;
      if (turn.totalSpeechBytes > maxSpeechBytes) throw new Error("Speech limit exceeded");
      turn.chunks.push(data.slice(headerBytes));
      return;
    }

    const message = JSON.parse(data);
    if (message.turn_id !== turn.id) return;
    const pending = turn.pending;
    if (message.type === "transcript_final" && typeof message.text === "string" && pending?.kind === "reply") {
      this.onTranscript({ turnId: turn.id, text: message.text });
      return;
    }
    if (pending?.kind === "reply" && turn.streamedReply) {
      if (message.type === "speech_caption" && message.sequence === turn.segments &&
          typeof message.text === "string" && message.text.length <= 1600) {
        turn.nextCaption = message.text;
      } else if (message.type === "answer_delta" && typeof message.text === "string") {
        this.onReply({ turnId: turn.id, kind: "text", text: message.text });
      } else if (message.type === "answer_final") {
        this.onReply({ turnId: turn.id, kind: "final" });
      } else if (message.type === "speech_segment") {
        const audio = this.takeSpeech(turn);
        if (!audio || message.segment !== turn.segments || turn.segments >= 12) {
          throw new Error("Unexpected speech segment");
        }
        turn.segments++;
        this.onReply({ turnId: turn.id, kind: "audio", audio });
      }
    }
    if (message.type === "error") {
      this.turn = undefined;
      this.fail(turn, message.warning);
      if (!pending) this.drop();
      return;
    }
    if (message.type === "turn_result" && pending?.kind === "reply") {
      clearTimeout(turn.timer);
      if (turn.streamedReply) this.onReply({ turnId: turn.id, kind: "speech_end" });
      turn.pending = undefined;
      if (!message.answer || turn.streamedReply) this.turn = undefined;
      pending.done({
        transcript: message.transcript, answer: message.answer, warning: message.warning, metrics: message.metrics,
        reply_mode: message.reply_mode, visual_evidence: message.visual_evidence,
        sources: message.sources, memory_matches: message.memory_matches,
        streamedSpeech: turn.streamedReply, speechWarning: message.speech_warning,
      });
    } else if (message.type === "speech_end" && pending?.kind === "speech") {
      clearTimeout(turn.timer);
      this.turn = undefined;
      const audio = message.ok ? this.takeSpeech(turn) : undefined;
      const text = typeof message.text === "string" ? message.text : undefined;
      pending.done({ audio, text, metrics: message.metrics ?? [] });
    }
  }
}
