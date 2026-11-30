"""provider-runtime: standalone FastAPI deployable (same-process, same repo).

Import path is ``apps.runtime_app`` (``backend/`` on sys.path; run from
``backend/`` via ``uvicorn apps.runtime_app.main:app``).

same-process: adapters stay canonical at ``tollms.services.gateway`` — this app
only wires them to versioned internal endpoints. See CUTOVER notes in
``wiring.py`` / ``credentials.py`` for the future file move.
"""

from apps.runtime_app.main import app, create_app  # noqa: F401
