import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

// E2E-APP-002 (stream-state half): an edit that triggers regeneration must
// refresh the edited message's history once the regeneration settles —
// otherwise a history dialog opened mid-stream pins the mid-stream fetch and
// never shows post-stream truth. Rendering ChatWorkspace needs heavy
// store/router mocking (same rationale as messageViewPager.test.ts), so
// assert the structural contract statically: the edit-regeneration path
// threads a settle callback that invalidates the edited message's history.

const workspace = readFileSync(join(__dirname, "..", "ChatWorkspace.tsx"), "utf8");

describe("edit regeneration settle contract", () => {
  it("attachRegeneration accepts a settle callback", () => {
    expect(workspace).toContain("onSettled?: () => void");
  });

  it("the edit path refreshes the edited message history when regeneration settles", () => {
    expect(workspace).toContain('["message-history", messageId]');
    const editIdx = workspace.indexOf("result.regeneration_started");
    const nextHandlerIdx = workspace.indexOf("const handleRegenerate", editIdx);
    expect(editIdx).toBeGreaterThan(-1);
    expect(nextHandlerIdx).toBeGreaterThan(editIdx);
    const editBlock = workspace.slice(editIdx, nextHandlerIdx);
    // The regeneration attach carries a fourth (settle) argument that
    // invalidates the edited message's history post-stream.
    expect(editBlock).toContain(
      "attachRegeneration(convId, result.regenerating_message_id, result.regenerating_message_id,",
    );
    expect(editBlock).toContain('["message-history", messageId]');
  });
});
