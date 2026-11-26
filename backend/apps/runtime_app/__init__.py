"""S2 Provider Runtime: standalone FastAPI deployable (Stage 1, same repo).

Import path is ``apps.runtime_app`` (``backend/`` on sys.path; run from
``backend/`` via ``uvicorn apps.runtime_app.main:app``).

Stage 1: adapters stay canonical at ``tollms.services.gateway`` — this app
only wires them to versioned internal endpoints. See CUTOVER notes in
``wiring.py`` / ``credentials.py`` for the future file move.
"""

from apps.runtime_app.main import app, create_app  # noqa: F401
