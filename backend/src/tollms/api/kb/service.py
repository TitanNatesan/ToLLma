"""KB business logic facade (V2 Phase 4 KB part, PY-02 split).

Thin delegates/re-exports only: the implementation lives in the cluster
modules (kbs/documents/jobs/migrations/retrieval_probe/ingest_worker).
Every name below is an alias of the canonical object, so
``tollms.api.kb.service.X`` keeps working for routers, tests, and seam
monkeypatching.

Seam contract: patchable defaults (``_default_qdrant_store``,
``_default_embed_query/batch``, ``_embd_client``, ``EmbdClient``,
``INGEST/RETRIEVE_*_TIMEOUT_S``) are READ via this module at call time
by the cluster modules (lazy ``from tollms.api.kb import service``), so
``monkeypatch.setattr(kb_service, ...)`` keeps working after the split.
"""

from __future__ import annotations

from tollms.api.kb import documents as _documents
from tollms.api.kb import ingest_worker as _ingest_worker
from tollms.api.kb import jobs as _jobs
from tollms.api.kb import kbs as _kbs
from tollms.api.kb import migrations as _migrations
from tollms.api.kb import retrieval_probe as _retrieval_probe
# Seam (see module docstring): tests patch kb.service.EmbdClient; cluster
# modules resolve it via this facade at call time.
from tollms.services.embeddings.client import EmbdClient as EmbdClient

# --- shared core (canonical home: kbs) ------------------------------------
INGEST_STEP_TIMEOUT_S = _kbs.INGEST_STEP_TIMEOUT_S
RETRIEVE_PROBE_TIMEOUT_S = _kbs.RETRIEVE_PROBE_TIMEOUT_S
_run_capped = _kbs._run_capped
ALLOWED_MIMES = _kbs.ALLOWED_MIMES
MAX_UPLOAD_BYTES = _kbs.MAX_UPLOAD_BYTES
DEFAULT_RETENTION_DAYS = _kbs.DEFAULT_RETENTION_DAYS
CONFIG_MAX_BYTES = _kbs.CONFIG_MAX_BYTES
RETRIEVAL_CONFIG_KEYS = _kbs.RETRIEVAL_CONFIG_KEYS
_validate_kb_configs = _kbs._validate_kb_configs
_member_org_ids = _kbs._member_org_ids
_scope_check = _kbs._scope_check
get_kb = _kbs.get_kb
_decode_cursor = _kbs._decode_cursor
_encode_cursor = _kbs._encode_cursor
_page = _kbs._page
_read_kb = _kbs._read_kb
_read_doc = _kbs._read_doc
_read_job = _kbs._read_job
_kb_tenant = _kbs._kb_tenant
_require_pinnable_model = _kbs._require_pinnable_model
create_kb = _kbs.create_kb
list_kbs = _kbs.list_kbs
patch_kb = _kbs.patch_kb
delete_kb = _kbs.delete_kb
get_retrieval_config = _kbs.get_retrieval_config
patch_retrieval_config = _kbs.patch_retrieval_config

# --- documents (canonical home: documents) --------------------------------
_doc_or_404 = _documents._doc_or_404
upload_document = _documents.upload_document
list_documents = _documents.list_documents
reindex_document = _documents.reindex_document
delete_document = _documents.delete_document
due_for_retention = _documents.due_for_retention

# --- jobs (canonical home: jobs) -------------------------------------------
_STAGE_TO_DOC = _jobs._STAGE_TO_DOC
get_job = _jobs.get_job
advance_job = _jobs.advance_job

# --- embedding migrations (canonical home: migrations) --------------------
_latest_migration = _migrations._latest_migration
_kb_chunk_ids = _migrations._kb_chunk_ids
_target_indexed_count = _migrations._target_indexed_count
_read_migration = _migrations._read_migration
start_migration = _migrations.start_migration
migration_status = _migrations.migration_status
cutover_migration = _migrations.cutover_migration
rollback_migration = _migrations.rollback_migration
retire_migration = _migrations.retire_migration

# --- retrieval probe (canonical home: retrieval_probe) --------------------
_can_view_kb_content = _retrieval_probe._can_view_kb_content
_default_qdrant_store = _retrieval_probe._default_qdrant_store
_embd_client = _retrieval_probe._embd_client
_embd_model_id = _retrieval_probe._embd_model_id
_check_dims = _retrieval_probe._check_dims
_default_embed_query = _retrieval_probe._default_embed_query
_default_embed_batch = _retrieval_probe._default_embed_batch
retrieve_test = _retrieval_probe.retrieve_test

# --- ingest worker (canonical home: ingest_worker) -------------------------
_PgMappingStore = _ingest_worker._PgMappingStore
run_ingest_job = _ingest_worker.run_ingest_job
