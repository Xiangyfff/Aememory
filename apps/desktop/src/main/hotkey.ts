import { execFile, spawn } from "node:child_process";
import { join } from "node:path";
import { createInterface } from "node:readline";
import { promisify } from "node:util";

const helper = join(__dirname, "hotkey.py");

export async function findGameWindows(python: string) {
  const { stdout } = await promisify(execFile)(python, [helper, "find"], { windowsHide: true, timeout: 3500 });
  return new Set(stdout.split(/\s+/).filter(id => /^\d+$/.test(id)));
}

export function monitorFocus(python: string, handle: string, notify: (active: boolean | null) => void) {
  const child = spawn(python, [helper, handle], { stdio: ["ignore", "pipe", "ignore"], windowsHide: true });
  const lines = createInterface({ input: child.stdout });
  let stopped = false;
  const timeout = setTimeout(() => child.kill(), 5000);
  lines.on("line", line => {
    if (stopped || (line !== "focused" && line !== "blurred")) return;
    clearTimeout(timeout);
    notify(line === "focused");
  });
  child.on("error", () => child.kill());
  child.once("close", () => {
    clearTimeout(timeout);
    if (!stopped) notify(null);
  });
  return () => {
    stopped = true;
    clearTimeout(timeout);
    child.kill();
  };
}
