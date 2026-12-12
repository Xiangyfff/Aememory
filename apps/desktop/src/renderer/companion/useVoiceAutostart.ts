import { useEffect, useRef, useState } from "react";
import type { EngineStatus, VoiceStartupStatus } from "../../transport/protocol";

type StartupInput = {
  engineStatus: EngineStatus;
  enabled: boolean;
  checking: boolean;
  deviceId: string;
  autoOpening: boolean;
  autoEnabled: boolean;
  voiceSessionId: string | null;
  busy: boolean;
  vadStatus: "off" | "opening" | "listening";
  enable(): Promise<void>;
  enableAuto(startVoice: boolean): Promise<void>;
  onStatus?(status: VoiceStartupStatus): void;
};

export function nextVoiceStartupAction(input: Pick<StartupInput,
  "engineStatus" | "checking" | "autoOpening" | "busy" | "enabled" | "deviceId" | "autoEnabled">,
  attempted: { microphone: boolean; conversation: boolean }, pending: boolean) {
  if (input.engineStatus !== "ready" || input.checking || input.autoOpening || input.busy || pending) return;
  if (!input.enabled && !attempted.microphone) return "microphone";
  if (input.enabled && input.deviceId && !attempted.conversation && !input.autoEnabled) return "conversation";
}

export function useVoiceAutostart(input: StartupInput) {
  const attempted = useRef({ microphone: false, conversation: false });
  const [pending, setPending] = useState(false);
  const heard = useRef(false);

  useEffect(() => {
    const action = nextVoiceStartupAction(input, attempted.current, pending);
    if (!action) return;
    attempted.current[action] = true;
    setPending(true);
    const start = action === "microphone" ? input.enable() : input.enableAuto(true);
    void start.finally(() => setPending(false));
  }, [input, pending]);

  useEffect(() => {
    if (input.vadStatus === "listening") heard.current = true;
    let status: VoiceStartupStatus = "starting";
    if (input.engineStatus === "failed") status = "attention";
    else if (input.engineStatus === "ready" && input.vadStatus === "listening") status = "listening";
    else if (input.engineStatus === "ready" && !pending && !input.checking && !input.autoOpening && !input.autoEnabled) {
      if (heard.current && !input.voiceSessionId) status = "idle";
      else if (attempted.current.conversation || (attempted.current.microphone && (!input.enabled || !input.deviceId))) {
        status = "attention";
      }
    }
    window.companion.publishVoiceStatus(status);
    input.onStatus?.(status);
  }, [input.engineStatus, input.vadStatus, input.checking, input.autoOpening, input.autoEnabled, input.enabled,
    input.deviceId, input.voiceSessionId, input.onStatus, pending]);
}
