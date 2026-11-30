"""Platform admin feature service: thin front over services.admin engines.

Router -> this module -> services.admin.* / services.analytics.ranges.
No logic here: every function delegates to its engine verbatim.
"""

from collections.abc import Awaitable, Callable
from sqlalchemy.orm import Session
from tollms.services.admin import AdminWindow as AdminWindow
from tollms.services.admin import api_keys as api_keys_service
from tollms.services.admin import cache as cache_service
from tollms.services.admin import costs as costs_service
from tollms.services.admin import dashboard as dashboard_service
from tollms.services.admin import errors as errors_service
from tollms.services.admin import health as health_service
from tollms.services.admin import live_health as live_health_service
from tollms.services.admin import media as media_service
from tollms.services.admin import models as models_service
from tollms.services.admin import providers as providers_service
from tollms.services.admin import tokens as tokens_service
from tollms.services.admin import usage as usage_service
from tollms.services.admin import users as users_service
from tollms.services.analytics.ranges import RangeQuery as RangeQuery
from tollms.services.analytics.ranges import resolve_range as resolve_range


def dashboard(db: Session, window: AdminWindow, limit: int = 10) -> dict:
    return dashboard_service.dashboard(db, window, limit=limit)


def api_keys(db: Session, window: AdminWindow, limit: int = 10) -> dict:
    return api_keys_service.api_keys(db, window, limit=limit)


def usage(db: Session, window: AdminWindow) -> dict:
    return usage_service.usage(db, window)


def models(db: Session, window: AdminWindow, limit: int = 10, search: str | None = None) -> dict:
    return models_service.models(db, window, limit=limit, search=search)


def providers(db: Session, window: AdminWindow, limit: int = 10) -> dict:
    return providers_service.providers(db, window, limit=limit)


def users(db: Session, window: AdminWindow, limit: int = 10, search: str | None = None) -> dict:
    return users_service.users(db, window, limit=limit, search=search)


def costs(db: Session, window: AdminWindow, limit: int = 10) -> dict:
    return costs_service.costs(db, window, limit=limit)


def tokens(db: Session, window: AdminWindow, limit: int = 10) -> dict:
    return tokens_service.tokens(db, window, limit=limit)


def cache(db: Session, window: AdminWindow, limit: int = 10) -> dict:
    return cache_service.cache(db, window, limit=limit)


def media(db: Session, window: AdminWindow, limit: int = 10) -> dict:
    return media_service.media(db, window, limit=limit)


def errors(db: Session, window: AdminWindow, limit: int = 10) -> dict:
    return errors_service.errors(db, window, limit=limit)


def health(db: Session) -> dict:
    return health_service.health(db)


def live_stream(is_disconnected: Callable[[], Awaitable[bool]]):
    return live_health_service.stream(is_disconnected)
