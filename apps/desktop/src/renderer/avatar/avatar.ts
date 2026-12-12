export {};
declare global {
  interface Window { avatar: {
    action(action: "begin" | "move" | "end" | "menu"): void;
    onSubtitle(listener: (text: string, onLeft: boolean, fading: boolean) => void): void;
    onVisualState(listener: (state: string) => void): void;
    onAppearance(listener: (opacity: number, motion: boolean) => void): void;
    onVoiceStatus(listener: (status: string, label: string) => void): void;
  } }
}
const subtitle = document.querySelector<HTMLElement>("#subtitle")!;
window.avatar.onAppearance((opacity, motion) => {
  subtitle.style.setProperty("--caption-opacity", String(opacity / 100));
  document.body.classList.toggle("no-motion", !motion);
  clearTimeout(reset);
  draw();
});
window.avatar.onSubtitle((text, onLeft, fading) => {
  document.body.classList.toggle("left", onLeft);
  subtitle.classList.toggle("fading", fading);
  subtitle.querySelector("span")!.textContent = text;
  subtitle.hidden = !text;
});
const button = document.querySelector<HTMLButtonElement>("#avatar")!;
window.avatar.onVoiceStatus((status, label) => {
  button.dataset.voice = status;
  button.title = label;
  button.setAttribute("aria-label", `语音助手 · ${label}`);
});
let state = "idle";
let stateReset: ReturnType<typeof setTimeout> | undefined;
function draw(frame?: string) {
  button.querySelector("span")!.textContent = frame ? "✦" : state === "mouth-open" ? "◎" : "◉";
  button.dataset.state = state;
}
window.avatar.onVisualState(next => {
  clearTimeout(reset);
  clearTimeout(stateReset);
  state = next;
  draw();
  if (next === "interrupted" || next === "error") stateReset = setTimeout(() => {
    state = "idle";
    draw();
  }, 450);
});
let press: { id: number; x: number; y: number; moved: boolean } | undefined;
let reset: ReturnType<typeof setTimeout> | undefined;
button.addEventListener("pointerdown", event => {
  if (event.button !== 0) return;
  press = { id: event.pointerId, x: event.screenX, y: event.screenY, moved: false };
  button.setPointerCapture(event.pointerId);
  window.avatar.action("begin");
});
button.addEventListener("pointermove", event => {
  if (!press || press.id !== event.pointerId) return;
  press.moved ||= Math.hypot(event.screenX - press.x, event.screenY - press.y) > 4;
  if (press.moved) window.avatar.action("move");
});
function finish(event: PointerEvent, react: boolean) {
  if (!press || event.pointerId !== press.id) return;
  if (react && !press.moved && state === "idle") {
    draw("tap");
    clearTimeout(reset);
    reset = setTimeout(() => draw(), 450);
  }
  press = undefined;
  window.avatar.action("end");
}
button.addEventListener("pointerup", event => finish(event, true));
button.addEventListener("pointercancel", event => finish(event, false));
button.addEventListener("lostpointercapture", event => finish(event, false));
button.addEventListener("contextmenu", event => {
  event.preventDefault();
  window.avatar.action("menu");
});
