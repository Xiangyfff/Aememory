import { spawn, type ChildProcess } from "node:child_process";
import { randomBytes } from "node:crypto";
import { existsSync } from "node:fs";
import { join } from "node:path";
import { createInterface } from "node:readline";
import { setTimeout as delay } from "node:timers/promises";
import type { EngineStatus } from "../transport/protocol";

export function createEngineProcess(root: () => string, userData: () => string, onExit: () => void) {
  let status: EngineStatus = "starting";
  let engine: ChildProcess | undefined;
  let engineExited: Promise<void> | undefined;
  let quitting = false;
  let engineEndpoint: { base: string; token: string } | undefined;
  const shutdown = new AbortController();
  const python = () => join(root(), "engine", ".venv", "Scripts", "python.exe");

  function request(path: string, method: "GET" | "POST" | "PUT" | "DELETE", timeout: number, body?: FormData | string, signal?: AbortSignal) {
    if (!engineEndpoint) throw new Error("Engine is not ready");
    const { base, token } = engineEndpoint;
    return fetch(base + path, {
      method,
      headers: { Authorization: `Bearer ${token}`, ...(typeof body === "string" ? { "Content-Type": "application/json" } : {}) },
      body,
      signal: AbortSignal.any([shutdown.signal, AbortSignal.timeout(timeout), ...(signal ? [signal] : [])]),
    });
  }

  async function startEngine() {
    const token = randomBytes(32).toString("hex");
    const signal = AbortSignal.any([shutdown.signal, AbortSignal.timeout(15_000)]);
    const child = spawn(python(), ["-m", "companion_engine", "--rag-dir", join(userData(), "rag")], {
      cwd: join(root(), "engine"),
      env: { ...process.env, COMPANION_ENGINE_TOKEN: token },
      stdio: ["ignore", "pipe", "inherit"],
      windowsHide: true,
    });
    engine = child;
    engineExited = new Promise((done) => {
      child.once("close", () => {
        engine = undefined;
        engineEndpoint = undefined;
        onExit();
        if (!quitting && status === "ready") status = "failed";
        done();
      });
    });
    child.on("error", (error) => console.error("Engine process error:", error));

    const lines = createInterface({ input: child.stdout });
    const port = await new Promise<number>((done, reject) => {
      const abort = () => lines.close();
      signal.addEventListener("abort", abort, { once: true });
      lines.once("close", () => {
        signal.removeEventListener("abort", abort);
        reject(new Error("Engine did not announce a listening port"));
      });
      lines.on("line", (line) => {
        const match = /^COMPANION_ENGINE_PORT=(\d+)$/.exec(line);
        if (match) {
          signal.removeEventListener("abort", abort);
          done(Number(match[1]));
        } else {
          console.info("[engine]", line);
        }
      });
      if (signal.aborted) abort();
    });

    const url = `http://127.0.0.1:${port}/health`;
    while (engine === child && !signal.aborted) {
      try {
        const response = await fetch(url, {
          headers: { Authorization: `Bearer ${token}` },
          signal: AbortSignal.any([signal, AbortSignal.timeout(1_000)]),
        });
        if (response.ok) {
          const health = await response.json();
          if (health.status === "ready" && health.protocol_version === "1" && engine === child && !signal.aborted) {
            status = "ready";
            engineEndpoint = { base: `http://127.0.0.1:${port}`, token };
            return;
          }
        }
      } catch {
        // The socket is allocated before Uvicorn starts handling requests.
      }
      await delay(200, undefined, { signal });
    }
    throw new Error("Engine health check did not succeed");
  }

  async function launchEngine() {
    if (engine && engineExited) await engineExited;
    if (quitting) return;
    try {
      await startEngine();
    } catch (error) {
      if (quitting) return;
      engine?.kill();
      status = "failed";
      console.error("Companion engine startup failed:", error);
    }
  }

  async function restart() {
    if (status !== "failed" || quitting) return;
    status = "starting";
    await launchEngine();
  }

  function stop() {
    quitting = true;
    shutdown.abort();
    if (!engine || !engineExited) return;
    engine.kill();
    return engineExited;
  }

  function fail() {
    status = "failed";
    engine?.kill();
  }

  return { request, python, launchEngine, restart, stop, fail,
    get status() { return status; },
    get endpoint() { return engineEndpoint; },
    get quitting() { return quitting; },
  };
}

export type EngineProcess = ReturnType<typeof createEngineProcess>;
