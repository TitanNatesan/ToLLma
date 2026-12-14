/**
 * Draft-send recovery marker. A send from the draft route learns its
 * conversation id from the stream meta; persisting it in sessionStorage lets
 * a reload that beats the `/c/{id}` router commit still adopt the
 * conversation. Every explicit "start fresh" action must clear it, or the
 * recovery effect would drag the draft route back to the old conversation.
 */
const PENDING_CONVERSATION_KEY = "tollma-pending-conversation";

export function readPendingConversation(): string | null {
  try {
    return sessionStorage.getItem(PENDING_CONVERSATION_KEY);
  } catch {
    // storage unavailable — treat as no pending conversation
    return null;
  }
}

export function setPendingConversation(id: string): void {
  try {
    sessionStorage.setItem(PENDING_CONVERSATION_KEY, id);
  } catch {
    // storage unavailable — the URL replace still runs in the live tab
  }
}

export function clearPendingConversation(): void {
  try {
    sessionStorage.removeItem(PENDING_CONVERSATION_KEY);
  } catch {
    // storage unavailable — nothing persisted, nothing to clear
  }
}
