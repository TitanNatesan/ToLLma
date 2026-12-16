"""Org audit event registry: human titles for every known audit action.

Leaf module — imports stdlib only. The audit list service enriches rows
with ``display_title`` from here (additive field); unknown actions fall
back to a humanized title so the UI never shows "Unknown event".
"""


def _ev(title: str, description: str, resource_type: str, category: str,
        security_sensitive: bool = False) -> dict:
    return {
        "title": title,
        "description": description,
        "resource_type": resource_type,
        "category": category,
        "security_sensitive": security_sensitive,
    }


EVENT_REGISTRY: dict[str, dict] = {
    # --- organization ----------------------------------------------------
    "org.created": _ev(
        "Organization created", "The organization was created.",
        "organization", "organization"),
    "org.updated": _ev(
        "Organization updated", "Organization profile fields were updated.",
        "organization", "organization"),
    # --- members ----------------------------------------------------------
    "member.invited": _ev(
        "Member invited", "An invitation was sent to a new member.",
        "member", "members", security_sensitive=True),
    "member.accepted": _ev(
        "Invitation accepted", "An invited user joined the organization.",
        "member", "members"),
    "member.rejected_invite": _ev(
        "Invitation declined", "An invited user declined to join.",
        "member", "members"),
    "member.requested": _ev(
        "Join requested", "A user requested to join the organization.",
        "member", "members"),
    "member.approved": _ev(
        "Join request approved", "A join request was approved.",
        "member", "members", security_sensitive=True),
    "member.request_rejected": _ev(
        "Join request rejected", "A join request was rejected.",
        "member", "members"),
    "member.suspended": _ev(
        "Member suspended", "A member's access was suspended.",
        "member", "members", security_sensitive=True),
    "member.resumed": _ev(
        "Member resumed", "A suspended member was reactivated.",
        "member", "members", security_sensitive=True),
    "member.removed": _ev(
        "Member removed", "A member was removed from the organization.",
        "member", "members", security_sensitive=True),
    "member.left": _ev(
        "Member left", "A member left the organization.",
        "member", "members"),
    # --- invitations -------------------------------------------------------
    "invite.expired": _ev(
        "Invitation expired", "A pending invitation expired.",
        "invitation", "members", security_sensitive=True),
    "invite.resent": _ev(
        "Invitation resent", "An invitation was resent with a fresh token.",
        "invitation", "members", security_sensitive=True),
    "invite.revoked": _ev(
        "Invitation revoked", "A pending invitation was revoked.",
        "invitation", "members", security_sensitive=True),
    # --- teams --------------------------------------------------------------
    "team.created": _ev(
        "Team created", "A team was created.",
        "team", "teams"),
    "team.updated": _ev(
        "Team updated", "A team was renamed or edited.",
        "team", "teams"),
    "team.deleted": _ev(
        "Team deleted", "A team was deleted.",
        "team", "teams", security_sensitive=True),
    "team.member_added": _ev(
        "Team member added", "A member was added to a team.",
        "team", "teams"),
    "team.member_removed": _ev(
        "Team member removed", "A member was removed from a team.",
        "team", "teams"),
    "team.sets_assigned": _ev(
        "Team permission sets assigned", "A team's permission sets changed.",
        "team", "teams", security_sensitive=True),
    # --- permission sets ------------------------------------------------------
    "set.created": _ev(
        "Permission set created", "A permission set was created.",
        "permission_set", "permissions"),
    "set.updated": _ev(
        "Permission set updated", "A permission set was updated.",
        "permission_set", "permissions"),
    "set.deleted": _ev(
        "Permission set deleted", "A permission set was deleted.",
        "permission_set", "permissions", security_sensitive=True),
    "set.assigned": _ev(
        "Permission set assigned", "Permission sets were assigned to a member.",
        "permission_set", "permissions", security_sensitive=True),
    # --- budgets ---------------------------------------------------------------
    "budget.cap_changed": _ev(
        "Budget cap changed", "The organization spend cap changed.",
        "budget", "budgets", security_sensitive=True),
    # --- providers / models -----------------------------------------------------
    "provider.created": _ev(
        "Provider created", "An organization provider was added.",
        "provider", "providers", security_sensitive=True),
    "provider.updated": _ev(
        "Provider updated", "An organization provider was updated.",
        "provider", "providers", security_sensitive=True),
    "provider.deleted": _ev(
        "Provider deleted", "An organization provider was deleted.",
        "provider", "providers", security_sensitive=True),
    "model.created": _ev(
        "Model registered", "A model was registered on an org provider.",
        "model", "providers"),
    "model.updated": _ev(
        "Model updated", "An organization model was updated.",
        "model", "providers"),
    "model.deleted": _ev(
        "Model deleted", "An organization model was deleted.",
        "model", "providers"),
    # --- api keys -----------------------------------------------------------------
    "key.issued": _ev(
        "API key issued", "An organization API key was issued.",
        "api_key", "keys", security_sensitive=True),
    "key.revoked": _ev(
        "API key revoked", "An organization API key was revoked.",
        "api_key", "keys", security_sensitive=True),
    "key.updated": _ev(
        "API key updated", "An organization API key's metadata changed.",
        "api_key", "keys", security_sensitive=True),
    "key.policy_updated": _ev(
        "API key policy updated", "An organization API key's policy changed.",
        "api_key", "keys", security_sensitive=True),
    "key.ip_rules_updated": _ev(
        "API key IP rules updated", "An organization API key's IP rules changed.",
        "api_key", "keys", security_sensitive=True),
    "key.models_updated": _ev(
        "API key models updated", "An organization API key's model access changed.",
        "api_key", "keys", security_sensitive=True),
    "key.rotated": _ev(
        "API key rotated", "An organization API key was rotated.",
        "api_key", "keys", security_sensitive=True),
    # --- prompt logs -----------------------------------------------------------------
    "prompt_logs.log.delete": _ev(
        "Prompt log deleted", "A prompt log entry was deleted.",
        "prompt_log", "prompt_logs", security_sensitive=True),
    "prompt_logs.purge": _ev(
        "Prompt logs purged", "Expired prompt log content was purged.",
        "prompt_log", "prompt_logs", security_sensitive=True),
    "prompt_logs.settings.update": _ev(
        "Prompt logging settings updated", "Prompt logging settings changed.",
        "prompt_log", "prompt_logs", security_sensitive=True),
    # --- conversations ------------------------------------------------------------------
    "conversation.deleted": _ev(
        "Conversation deleted", "A conversation was deleted.",
        "conversation", "conversations"),
    # --- workspace resources: agents, tools, MCP, secrets, KB, memory, evals ---
    "agent.created": _ev("Agent created", "An organization agent was created.", "agent", "agents"),
    "agent.updated": _ev("Agent updated", "An organization agent was updated.", "agent", "agents"),
    "agent.deleted": _ev("Agent deleted", "An organization agent was deleted.", "agent", "agents", security_sensitive=True),
    "agent.version_created": _ev("Agent version created", "A new agent version draft was created.", "agent", "agents"),
    "agent.published": _ev("Agent published", "An agent version was published or rolled back.", "agent", "agents", security_sensitive=True),
    "agent.rolled_back": _ev("Agent rolled back", "An agent was rolled back to a prior version.", "agent", "agents", security_sensitive=True),
    "agent.archived": _ev("Agent version archived", "An agent version was archived.", "agent", "agents", security_sensitive=True),
    "agent.grant_created": _ev("Agent grant created", "An agent was shared with a user or team.", "agent", "agents", security_sensitive=True),
    "agent.grant_deleted": _ev("Agent grant deleted", "An agent grant was revoked.", "agent", "agents", security_sensitive=True),
    "agent.run_started": _ev("Agent run started", "An agent run was started in the organization.", "agent", "agents"),
    "tool.created": _ev("Tool created", "An organization tool was created.", "tool", "tools"),
    "tool.updated": _ev("Tool updated", "An organization tool was updated.", "tool", "tools", security_sensitive=True),
    "tool.deleted": _ev("Tool deleted", "An organization tool was deleted.", "tool", "tools", security_sensitive=True),
    "tool.credential_bound": _ev("Tool credential bound", "A secret was bound to an organization tool.", "tool", "tools", security_sensitive=True),
    "tool.test_invoked": _ev("Tool test-invoked", "An organization tool was test-invoked.", "tool", "tools", security_sensitive=True),
    "mcp_server.created": _ev("MCP server created", "An organization MCP server was created.", "mcp_server", "tools", security_sensitive=True),
    "mcp_server.updated": _ev("MCP server updated", "An organization MCP server was updated.", "mcp_server", "tools", security_sensitive=True),
    "mcp_server.deleted": _ev("MCP server deleted", "An organization MCP server was deleted.", "mcp_server", "tools", security_sensitive=True),
    "mcp_server.discovered": _ev("MCP server discovered", "Tools were discovered from an organization MCP server.", "mcp_server", "tools"),
    "secret.created": _ev("Secret created", "An organization secret was created.", "secret", "secrets", security_sensitive=True),
    "secret.updated": _ev("Secret updated", "An organization secret metadata was updated.", "secret", "secrets", security_sensitive=True),
    "secret.deleted": _ev("Secret deleted", "An organization secret was deleted.", "secret", "secrets", security_sensitive=True),
    "secret.rotated": _ev("Secret rotated", "An organization secret was rotated.", "secret", "secrets", security_sensitive=True),
    "kb.created": _ev("Knowledge base created", "An organization knowledge base was created.", "kb", "kb"),
    "kb.updated": _ev("Knowledge base updated", "An organization knowledge base was updated.", "kb", "kb"),
    "kb.deleted": _ev("Knowledge base deleted", "An organization knowledge base was deleted.", "kb", "kb", security_sensitive=True),
    "kb.document_uploaded": _ev("KB document uploaded", "A document was uploaded to an organization knowledge base.", "kb", "kb"),
    "kb.document_reindexed": _ev("KB document reindexed", "A document was queued for reindexing.", "kb", "kb"),
    "kb.document_deleted": _ev("KB document deleted", "A document was deleted from an organization knowledge base.", "kb", "kb", security_sensitive=True),
    "kb.migration_started": _ev("KB embedding migration started", "A knowledge base embedding migration was started.", "kb", "kb"),
    "kb.migration_cutover": _ev("KB embedding migration cut over", "A knowledge base embedding migration was cut over.", "kb", "kb", security_sensitive=True),
    "kb.migration_rolled_back": _ev("KB embedding migration rolled back", "A knowledge base embedding migration was rolled back.", "kb", "kb", security_sensitive=True),
    "kb.migration_retired": _ev("KB embedding migration retired", "A knowledge base embedding migration was retired.", "kb", "kb", security_sensitive=True),
    "memory.created": _ev("Memory fact created", "An organization memory fact was created.", "memory", "memory"),
    "memory.corrected": _ev("Memory fact corrected", "An organization memory fact was corrected.", "memory", "memory"),
    "memory.deleted": _ev("Memory fact deleted", "An organization memory fact was deleted.", "memory", "memory", security_sensitive=True),
    "memory.reembedded": _ev("Memory fact re-embedded", "An organization memory fact was queued for re-embedding.", "memory", "memory"),
    "memory.rolled_back": _ev("Memory embedding rolled back", "An organization memory fact embedding was rolled back.", "memory", "memory"),
    "eval.dataset_created": _ev("Eval dataset created", "An organization eval dataset was created.", "eval", "evals"),
    "eval.items_added": _ev("Eval items added", "Items were added to an organization eval dataset.", "eval", "evals"),
    "eval.run_started": _ev("Eval run started", "An organization eval run was started.", "eval", "evals", security_sensitive=True),
}


def format_event(action: str | None) -> str:
    """Human title for an audit action. Known actions use the registry;
    anything else is humanized (never "Unknown event")."""
    if action and action in EVENT_REGISTRY:
        return EVENT_REGISTRY[action]["title"]
    text = (action or "").replace("_", " ").replace(".", " ").replace("-", " ").strip()
    if not text:
        return "Event"
    return " ".join(word[:1].upper() + word[1:] for word in text.split())
