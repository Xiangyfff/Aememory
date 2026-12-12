import type { RealtimeConnection } from "../transport/realtime";

export type DesktopConversation = { id: string; voice: boolean; controller: AbortController; cancelling?: Promise<void>;
  realtime?: RealtimeConnection };
let activeConversation: DesktopConversation | undefined;

function closeRealtime(conversation: DesktopConversation | undefined) {
  if (!conversation) return;
  conversation.realtime?.close();
  conversation.realtime = undefined;
}

function abortConversation() {
  closeRealtime(activeConversation);
  activeConversation?.controller.abort();
  activeConversation = undefined;
}

function findConversation(id: unknown) {
  return activeConversation?.id === id ? activeConversation : undefined;
}

export const conversations = {
  closeRealtime, abort: abortConversation, find: findConversation,
  get voice() { return activeConversation; },
  set voice(value) { activeConversation = value; },
};
