import { appendFileSync, mkdirSync } from "node:fs";
import { join, resolve } from "node:path";
import { app } from "electron";
import type { DiagnosticMetric } from "../transport/protocol";

const root = () => resolve(app.getAppPath(), "../..");
export const desktopStages = new Set(["capture_permission", "capture_stream", "capture_video", "capture_session", "recording", "vad_endpoint", "prepare", "first_reply", "text_ready", "first_audio", "playback",
  "pcm_received", "barge_in_stop", "turn_total", "turn_request", "speech_request", "proactive"]);
export const desktopErrors = new Set(["cancelled", "timeout", "media_error", "missing_frame", "playback_error",
  "transport_error", "not_ready", "invalid_media"]);

export function recordMetric(turnId: string, { stage, ms, error }: DiagnosticMetric) {
  const directory = join(root(), "logs");
  try {
    mkdirSync(directory, { recursive: true });
    const entry = { time: new Date().toISOString(), turn_id: turnId, stage, ms, error };
    appendFileSync(join(directory, "desktop.jsonl"), JSON.stringify(entry) + "\n");
  } catch {
    // Diagnostics must not interrupt a turn.
  }
}

export function engineMetrics(response: Response): DiagnosticMetric[] {
  const header = response.headers.get("X-Companion-Diagnostics");
  try {
    return header ? JSON.parse(header) : [];
  } catch {
    return [];
  }
}
