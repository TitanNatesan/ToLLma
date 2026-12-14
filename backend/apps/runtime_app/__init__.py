"""provider-runtime: standalone FastAPI deployable (same-process, same repo).

Import path is ``apps.runtime_app`` (``backend/`` on sys.path; run from
``backend/`` via ``uvicorn apps.runtime_app.main:app``).

adapters are owned here (``apps.runtime_app.adapters`` + ``factory`` +
``dispatch``: verbatim gateway copies, CUTOVER Phase 1); the gateway originals
stay until Phase 3 deletes them after review. See ``wiring.py`` / ``credentials.py``.
"""

from apps.runtime_app.main import app, create_app  # noqa: F401
