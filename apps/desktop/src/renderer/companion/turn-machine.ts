/**
 * 一次回合的状态机（纯函数，无 React、无副作用）。
 *
 * 目的：客户端原先用 active/busy/phase 三个变量各写各的，取消、迟到结果、
 * 播报失败会互相覆盖。这里把「一次回合能处在哪些状态、什么事件能把它们推到哪里」
 * 收成一张表，非法迁移一律吞掉并计数（stale），不再抛到 UI。
 */
export type TurnPhase = "idle" | "recording" | "submitting" | "waiting" | "playing" | "failed";

export type TurnSource = "auto" | "proactive";

export type TurnEvent =
  | { type: "start"; turnId: string; source: TurnSource }
  | { type: "seal"; releasedAt: number }
  | { type: "submitted"; frames: number }
  | { type: "reply"; streamed: boolean }
  | { type: "speechStarted" }
  | { type: "finished" }
  | { type: "cancel"; reason: string }
  | { type: "failed"; error: string }
  | { type: "reset" };

export type TurnMachineState = {
  phase: TurnPhase;
  turnId: string | null;
  source: TurnSource | null;
  stale: number;
  lastCancel?: string;
  lastError?: string;
};

export const initialTurnState: TurnMachineState = {
  phase: "idle",
  turnId: null,
  source: null,
  stale: 0,
};

type Transition = (state: TurnMachineState, event: TurnEvent) => TurnMachineState | null;

function idle(state: TurnMachineState, event: TurnEvent): TurnMachineState | null {
  if (event.type === "start") {
    // 主动交流不收音，起来就直接等播报。
    return {
      ...state, phase: event.source === "proactive" ? "waiting" : "recording",
      turnId: event.turnId, source: event.source, lastCancel: undefined, lastError: undefined,
    };
  }
  return null;
}

const TABLE: Record<TurnPhase, Transition> = {
  idle,
  recording: (state, event) => {
    if (event.type === "seal") return { ...state, phase: "submitting" };
    return null;
  },
  submitting: (state, event) => {
    if (event.type === "submitted") return { ...state, phase: "waiting" };
    return null;
  },
  waiting: (state, event) => {
    // 流式：音频边到边播；整段：先合成，speechStarted 再算 playing。
    if (event.type === "reply") return { ...state, phase: event.streamed ? "playing" : "waiting" };
    if (event.type === "speechStarted") return { ...state, phase: "playing" };
    return null;
  },
  playing: (state, event) => {
    if (event.type === "speechStarted") return state;
    return null;
  },
  failed: () => null,
};

export function reduceTurn(state: TurnMachineState, event: TurnEvent): TurnMachineState {
  if (event.type === "cancel") {
    return { ...state, phase: "idle", turnId: null, source: null, lastCancel: event.reason };
  }
  if (event.type === "finished") {
    if (state.phase === "failed") return { ...state, stale: state.stale + 1 };
    return { ...state, phase: "idle", turnId: null, source: null };
  }
  if (event.type === "failed") {
    return { ...state, phase: "failed", lastError: event.error };
  }
  if (event.type === "reset") {
    return { ...initialTurnState };
  }
  if (state.phase === "idle" && event.type !== "start") {
    return { ...state, stale: state.stale + 1 };
  }
  const next = TABLE[state.phase](state, event);
  if (next) return next;
  return { ...state, stale: state.stale + 1 };
}

/** 界面相位映射：三个 wire 相位（录音/思考/播报）之外的状态都折叠成 idle。 */
export function displayPhase(state: TurnMachineState): "idle" | "recording" | "thinking" | "playing" {
  switch (state.phase) {
    case "recording": return "recording";
    case "submitting":
    case "waiting": return "thinking";
    case "playing": return "playing";
    default: return "idle";
  }
}
