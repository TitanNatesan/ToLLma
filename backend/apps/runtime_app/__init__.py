"""provider-runtime: standalone FastAPI deployable (same-process, same repo).

Import path is ``apps.runtime_app`` (``backend/`` on sys.path; run from
``backend/`` via ``uvicorn apps.runtime_app.main:app``).

provider adapters and dispatch are the canonical
``tollms.services.adapters`` modules, assembled here by ``wiring.py``;
credentials resolve over HTTP via ``credentials.py``. See those modules.
"""

from apps.runtime_app.main import app, create_app  # noqa: F401
