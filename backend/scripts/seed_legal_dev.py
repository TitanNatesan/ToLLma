"""Seed the local dev legal registry with the 20 bundled documents.

Dev-only fixture: the E2E trust suite expects the live registry to carry the
20 published documents (frontend bundled catalogue mirrors them). Documents
are upserted through the canonical service (content hash computed there) and
published at version 1.0.0; an already-published version is skipped, so the
script is idempotent.

Run inside the platform container::

    docker compose exec -T platform-workspace python /app/scripts/seed_legal_dev.py
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

from tollms.api.legal import service as legal_service
from tollms.core.exceptions import ConflictError
from tollms.db.session import SessionLocal

# slug -> source markdown under docs/legal/
DOCS: dict[str, str] = {
    "terms-of-service": "01-terms-of-service.md",
    "privacy-notice": "02-privacy-notice.md",
    "cookie-policy": "03-cookie-policy.md",
    "data-processing-addendum": "04-dpa.md",
    "subprocessor-list": "05-subprocessor-list.md",
    "retention-deletion-policy": "06-retention-deletion.md",
    "infosec-overview": "07-infosec-overview.md",
    "acceptable-use-policy": "08-acceptable-use.md",
    "sla": "09-sla.md",
    "support-policy": "10-support-policy.md",
    "coordinated-disclosure": "11-coordinated-disclosure.md",
    "responsible-ai-use": "12-responsible-ai-use.md",
    "model-provider-disclosure": "13-model-provider-disclosure.md",
    "copyright-dmca": "14-copyright-dmca.md",
    "law-enforcement-policy": "15-law-enforcement-policy.md",
    "transparency-report": "16-transparency-report.md",
    "grievance-redressal": "17-grievance-redressal.md",
    "age-eligibility": "18-age-eligibility.md",
    "selfhost-operator-guide": "19-selfhost-operator-guide.md",
    "dsr-procedure": "20-dsr-procedure.md",
}

VERSION = "1.0.0"
LOCALE = "en-IN"
LEGAL_DIR = Path(__file__).resolve().parents[2] / "docs" / "legal"


def _title(body: str, slug: str) -> str:
    for line in body.splitlines():
        if line.startswith("# "):
            return line[2:].strip()
    return slug.replace("-", " ").title()


def main() -> int:
    db = SessionLocal()
    created = skipped = 0
    try:
        for slug, filename in DOCS.items():
            path = LEGAL_DIR / filename
            if not path.exists():
                print(f"missing source: {path}", file=sys.stderr)
                return 2
            body = path.read_text(encoding="utf-8")
            try:
                legal_service.upsert_document(
                    db,
                    slug=slug,
                    version=VERSION,
                    title=_title(body, slug),
                    locale=LOCALE,
                    body=body,
                    requires_reaccept=False,
                    effective_at=None,
                    publish=True,
                )
                created += 1
            except ConflictError:
                skipped += 1
    finally:
        db.close()
    print(f"seed_legal_dev: created={created} skipped(already published)={skipped} total={len(DOCS)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
