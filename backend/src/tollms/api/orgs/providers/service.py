"""Org provider service — thin delegating wrapper (URL compatibility).

Canonical implementation lives in
``tollms.api.providers.organization_service``; this module only re-exports
every public name so existing importers (org routers) keep working
unchanged. New code must import from the canonical
module directly.
"""

from tollms.api.models.schemas import ModelRead as ModelRead
from tollms.api.models.schemas import ModelUpdate as ModelUpdate
from tollms.api.models.schemas import read_model as read_model
from tollms.api.providers.organization_service import (
    create_org_provider,
    register_org_provider,
    list_org_providers,
    list_org_provider_models,
    list_org_models,
    create_org_model,
    update_org_model,
    delete_org_model,
    update_org_provider,
    delete_org_provider,
)

__all__ = [
    'create_org_provider',
    'register_org_provider',
    'list_org_providers',
    'list_org_provider_models',
    'list_org_models',
    'create_org_model',
    'update_org_model',
    'delete_org_model',
    'update_org_provider',
    'delete_org_provider',
]
