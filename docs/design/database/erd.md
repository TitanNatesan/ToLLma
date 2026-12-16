# Entity-Relationship Diagrams

Core relationships across ToLLma domains. These are logical ERDs; exact column lists live in `backend/src/tollms/models/*.py`.

## Identity, tenancy, keys, and budgets

```mermaid
erDiagram
    users ||--o{ memberships : "joins"
    organizations ||--o{ memberships : "has"
    organizations ||--o{ teams : "owns"
    teams ||--o{ team_memberships : "groups"
    users ||--o{ team_memberships : "member of"
    organizations ||--o{ permission_sets : "owns"
    permission_sets ||--o{ permission_set_permissions : "contains"
    users ||--o{ membership_permission_sets : "granted"
    membership_permission_sets }o--|| memberships : "for"
    permission_sets ||--o{ membership_permission_sets : "assigned"
    teams ||--o{ team_permission_sets : "granted"
    permission_sets ||--o{ team_permission_sets : "assigned"
    organizations ||--o{ invitations : "sends"
    users ||--o{ api_keys : "owns personal"
    organizations ||--o{ api_keys : "issues org"
    api_keys ||--|| api_key_policies : "policy"
    api_keys ||--o{ api_key_ip_rules : "ip rules"
    api_keys ||--o{ api_key_model_permissions : "model allow-list"
    api_keys ||--o{ api_request_logs : "legacy projection"
    api_keys ||--o{ usage_ledger : "canonical usage"
    api_keys ||--o{ budget_holds : "durable holds"
    api_keys ||--|| key_routing_configs : "routing"
    key_routing_configs ||--o{ routing_decisions : "decisions"
    budget_pools ||--o{ budget_events : "events"
    users ||--o{ budget_pools : "scoped"
    organizations ||--o{ budget_pools : "scoped"
    budget_pools ||--o{ budget_holds : "holds"
    budget_holds ||--o| usage_ledger : "finalize links"
    users ||--o{ audit_logs : "actor"
    organizations ||--o{ audit_logs : "org"
```

## Providers, models, repository

```mermaid
erDiagram
    users ||--o{ providers : "personal providers"
    organizations ||--o{ providers : "org providers"
    providers ||--o{ models : "registers"
    provider_catalog ||--o{ model_repository : "catalog slug"
    canonical_model ||--o{ model_repository : "canonical link"
    model_repository_sources ||--o{ model_repository_sync_runs : "sync runs"
    model_repository_sync_runs ||--o{ model_repository : "snapshots"
    models }o--|| embedding_models : "embedding registry separate"
    embedding_models ||--o{ kb_chunk_embeddings : "model pin"
    embedding_models ||--o{ kb_documents : "kb pin"
    embedding_models ||--o{ memory_facts : "memory pin"
    providers ||--o{ provider_policies : "governance"
    provider_catalog ||--o{ canonical_model : "models.dev canonical"
```

## Conversations, messages, shares, search

```mermaid
erDiagram
    users ||--o{ conversations : "owns"
    conversations ||--o{ messages : "contains"
    messages ||--o{ messages : "parent of"
    messages ||--o{ message_versions : "snapshots"
    messages ||--o{ generation_runs : "attempts"
    conversations ||--o| messages : "active leaf"
    messages ||--o{ attachments : "media"
    conversations ||--o{ conversation_shares : "shared"
    conversations ||--o{ conversation_search_index : "indexed"
    users ||--o{ request_logs : "requests"
    conversations ||--o{ request_logs : "logs"
    users ||--o{ export_events : "exports"
```

## Knowledge bases, memory, prompts, evals

```mermaid
erDiagram
    users ||--o{ knowledge_bases : "owns personal"
    organizations ||--o{ knowledge_bases : "owns org"
    knowledge_bases ||--o{ kb_documents : "documents"
    kb_documents ||--o{ kb_chunks : "chunks"
    kb_chunks ||--o{ kb_chunk_embeddings : "vector mappings"
    knowledge_bases ||--o{ kb_ingest_jobs : "jobs"
    knowledge_bases ||--o{ kb_embedding_migrations : "migrations"
    users ||--o{ memory_facts : "memory"
    organizations ||--o{ memory_facts : "org memory"
    memory_facts ||--o{ memory_fact_embeddings : "vectors"
    users ||--o{ prompt_templates : "prompts"
    prompt_templates ||--o{ prompt_versions : "versions"
    prompt_templates ||--o{ prompt_associations : "associations"
    users ||--o{ eval_datasets : "datasets"
    eval_datasets ||--o{ eval_items : "items"
    eval_datasets ||--o{ eval_runs : "runs"
    eval_datasets ||--o{ eval_results : "results"
    eval_runs ||--o{ eval_results : "attempt results"
    eval_runs ||--o{ scores : "judgments"
```

## Agents, tools, secrets, guardrails, observability

```mermaid
erDiagram
    users ||--o{ agents : "owns personal"
    organizations ||--o{ agents : "owns org"
    agents ||--o{ agent_versions : "versions"
    agent_versions ||--o{ agent_tool_bindings : "tool bindings"
    agent_versions ||--o{ agent_kb_bindings : "kb bindings"
    agent_versions ||--o{ agent_guardrail_bindings : "guardrail bindings"
    agents ||--o{ agent_grants : "grants"
    agents ||--o{ agent_runs : "runs"
    agent_runs ||--o{ agent_steps : "steps"
    agent_runs ||--o{ agent_approvals : "approvals"
    agent_steps ||--o{ agent_approvals : "parked step"
    tools ||--o{ tool_credentials : "credentials"
    tools ||--o{ tool_invocations : "invocations"
    mcp_servers ||--o{ tools : "discovered tools"
    users ||--o{ secrets : "vault"
    secrets ||--o{ secret_versions : "versions"
    secrets ||--o{ secret_access_events : "access audit"
    guardrail_policies ||--o{ guardrail_rules : "rules"
    guardrail_policies ||--o{ guardrail_evaluator_configs : "evaluators"
    guardrail_policies ||--o{ guardrail_assignments : "assignments"
    guardrail_policies ||--o{ guardrail_triggers : "triggers"
    users ||--o{ prompt_logs : "logs"
    organizations ||--o{ prompt_logs : "org logs"
    prompt_logs ||--o{ scores : "scores"
    traces ||--o{ spans : "spans"
    traces ||--o{ prompt_logs : "trace_id correlation"
```

## Compliance, legal, privacy

```mermaid
erDiagram
    users ||--o{ consent_records : "consents"
    users ||--o{ dsr_requests : "requests"
    dsr_requests ||--o{ dsr_events : "events"
    users ||--o{ retention_policies : "policies"
    legal_documents ||--o{ legal_acceptances : "acceptances"
    users ||--o{ legal_acceptances : "accepts"
    users ||--o{ legal_requests : "requests"
    organizations ||--o{ incidents : "cases"
    users ||--o{ security_audit : "actor"
    organizations ||--o{ security_audit : "org"
    users ||--o{ purge_audit_log : "purged subject"
```
