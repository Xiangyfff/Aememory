export type CaptureKind = "microphone" | "game";

export class CapturePolicy {
  private enabled = false;
  private grants = new Set<CaptureKind>();
  revision = 0;

  resume() {
    this.enabled = true;
  }

  pause() {
    this.enabled = false;
    this.grants.clear();
    this.revision++;
  }

  setGrant(kind: CaptureKind, allowed: boolean) {
    if (allowed && !this.enabled) throw new Error("Capture is paused");
    if (allowed === this.grants.has(kind)) return;
    if (allowed) this.grants.add(kind);
    else this.grants.delete(kind);
    this.revision++;
  }

  isEnabled() {
    return this.enabled;
  }

  canCapture(kind: CaptureKind) {
    return this.enabled && this.grants.has(kind);
  }

  canUpload() {
    return this.canCapture("microphone") && this.canCapture("game");
  }
}
