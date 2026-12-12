import { useEffect, useRef, useState } from "react";

export function stopTracks(stream?: MediaStream) {
  stream?.getTracks().forEach((track) => track.stop());
}

export function microphoneError(error: unknown) {
  if (error instanceof DOMException) {
    if (error.name === "NotAllowedError") return "麦克风访问被拒绝。请检查 Windows 麦克风隐私设置。";
    if (error.name === "NotFoundError" || error.name === "OverconstrainedError") {
      return "找不到所选麦克风，请重新连接并选择设备。";
    }
  }
  return "无法使用麦克风，请检查设备连接或是否被其他应用占用。";
}

/** 麦克风设备与录音前的授权/探测，不涉及一次具体录音的生命周期。 */
export function useRecording({ mounted, setMessage }: {
  mounted: { current: boolean };
  setMessage: (text: string) => void;
}) {
  const [devices, setDevices] = useState<MediaDeviceInfo[]>([]);
  const [deviceId, setDeviceId] = useState("");
  const [enabled, setEnabled] = useState(false);
  const [checking, setChecking] = useState(false);
  const deviceProbe = useRef<MediaStream | null>(null);
  const probing = useRef(false);

  async function refreshDevices() {
    const inputs = (await navigator.mediaDevices.enumerateDevices())
      .filter((device) => device.kind === "audioinput" && device.deviceId);
    setDevices(inputs);
    setDeviceId((previous) => inputs.some((device) => device.deviceId === previous)
      ? previous : inputs[0]?.deviceId ?? "");
  }

  async function enable() {
    if (probing.current) return;
    probing.current = true;
    setChecking(true);
    try {
      await window.companion.setCaptureGrant("microphone", true);
      if (!mounted.current) return;
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      if (!mounted.current) {
        stopTracks(stream);
        return;
      }
      deviceProbe.current = stream;
      try {
        await refreshDevices();
      } finally {
        stopTracks(stream);
        deviceProbe.current = null;
      }
      if (!mounted.current) return;
      setEnabled(true);
      setMessage("就绪。");
    } catch (error) {
      if (mounted.current) {
        void window.companion.setCaptureGrant("microphone", false).catch(() => {});
        setMessage(microphoneError(error));
      }
    } finally {
      probing.current = false;
      if (mounted.current) setChecking(false);
    }
  }

  useEffect(() => {
    if (!enabled) return;
    const refresh = () => void refreshDevices().catch(() => setMessage("无法刷新麦克风列表。"));
    navigator.mediaDevices.addEventListener("devicechange", refresh);
    return () => navigator.mediaDevices.removeEventListener("devicechange", refresh);
  }, [enabled]);

  useEffect(() => () => {
    stopTracks(deviceProbe.current ?? undefined);
    deviceProbe.current = null;
  }, []);

  return { devices, deviceId, setDeviceId, enabled, checking, enable, refreshDevices };
}
