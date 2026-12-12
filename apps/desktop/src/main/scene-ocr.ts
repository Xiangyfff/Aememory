import type { SceneRecognition } from "../transport/protocol";

// No local OCR adapter ships in the generic build.
export const titleRegionCount = 0;
export const maxTitleRegionBytes = 0;
export async function recognizeScene(..._args: unknown[]): Promise<SceneRecognition> {
  return { status: "failed" };
}
