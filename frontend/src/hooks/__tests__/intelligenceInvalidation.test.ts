import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { QueryClient } from "@tanstack/react-query";
import { invalidateIntelligence } from "../useConversationSearch";

// E2E-APP-002: editing a message creates server-side version 2, but the UI
// never surfaced history affordances — the message-history cache backing the
// version-history dialog was never invalidated by any intelligence mutation.
// These tests pin the settlement contract: every version-touching mutation
// marks the edited message's history stale alongside the conversation keys,
// and legacy (message-less) callers keep their exact prior key set.

const CONVERSATION_KEYS = [
  "conversation",
  "conversation-tree",
  "conversation-path",
  "branches",
  "request-logs",
  "shares",
] as const;

function seededClient() {
  const qc = new QueryClient();
  const convId = "conv-1";
  const msgId = "msg-1";
  for (const root of CONVERSATION_KEYS) qc.setQueryData([root, convId], { id: convId });
  qc.setQueryData(["message-history", msgId], { message_id: msgId, versions: [] });
  qc.setQueryData(["message-history", "msg-other"], { message_id: "msg-other", versions: [] });
  qc.setQueryData(["conversations", ""], []);
  qc.setQueryData(["analytics-widgets"], []);
  qc.setQueryData(["unrelated"], { keep: true });
  return { qc, convId, msgId };
}

describe("invalidateIntelligence", () => {
  it("marks conversation keys, list keys, and the edited message history stale", () => {
    const { qc, convId, msgId } = seededClient();
    invalidateIntelligence(qc, convId, msgId);
    for (const root of CONVERSATION_KEYS) {
      expect(qc.getQueryState([root, convId])?.isInvalidated).toBe(true);
    }
    expect(qc.getQueryState(["message-history", msgId])?.isInvalidated).toBe(true);
    expect(qc.getQueryState(["conversations", ""])?.isInvalidated).toBe(true);
    expect(qc.getQueryState(["analytics-widgets"])?.isInvalidated).toBe(true);
  });

  it("leaves other messages' history and unrelated queries untouched", () => {
    const { qc, convId, msgId } = seededClient();
    invalidateIntelligence(qc, convId, msgId);
    expect(qc.getQueryState(["message-history", "msg-other"])?.isInvalidated).not.toBe(true);
    expect(qc.getQueryState(["unrelated"])?.isInvalidated).not.toBe(true);
    expect(qc.getQueryData(["unrelated"])).toEqual({ keep: true });
  });

  it("keeps the legacy key set when no message id is given (branch/share paths)", () => {
    const { qc, convId, msgId } = seededClient();
    invalidateIntelligence(qc, convId);
    for (const root of CONVERSATION_KEYS) {
      expect(qc.getQueryState([root, convId])?.isInvalidated).toBe(true);
    }
    expect(qc.getQueryState(["message-history", msgId])?.isInvalidated).not.toBe(true);
  });

  it("never throws without a conversation id", () => {
    const { qc } = seededClient();
    expect(() => invalidateIntelligence(qc, null, "msg-1")).not.toThrow();
    expect(qc.getQueryState(["message-history", "msg-1"])?.isInvalidated).toBe(true);
  });
});

const source = readFileSync(join(__dirname, "..", "useConversationSearch.ts"), "utf8");

describe("intelligence mutation wiring contract", () => {
  it("edit/regenerate/activate pass the message id so its history refreshes post-edit", () => {
    expect(source).toContain('["message-history", messageId]');
    expect(source).toContain("variables.messageId");
  });
});
