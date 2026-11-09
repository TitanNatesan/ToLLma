"""Eval framework engines (Phase 6.4–6.6).

ORM-agnostic: every engine works against injected PG callables / plain
mappings (the Phase 4 services pattern), so sibling-owned tables
(``eval_datasets``, ``eval_items``, ``eval_runs``) can land later without
touching this code. No imports from ``api/`` or ``models/``.
"""

from tollms.services.evals.metrics import (  # noqa: F401
    TARGET_TYPES,
    CaseScore,
    aggregate,
    score_case,
)
from tollms.services.evals.runner import (  # noqa: F401
    CaseOutcome,
    EvalStore,
    RunSummary,
    run_eval,
)
from tollms.services.evals.analysis import (  # noqa: F401
    attribute_failures,
    compare_runs,
)
