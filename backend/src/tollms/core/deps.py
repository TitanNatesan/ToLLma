"""Shared FastAPI dependencies (deprecated).

Import from `tollms.core.dependencies` instead; this module only
re-exports `get_db` for backwards compatibility.
"""

from tollms.core.dependencies import get_db  # noqa: F401
