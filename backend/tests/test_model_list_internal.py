"""POST /internal/v1/model-list: owner scope, liveness, ordering, shape, gates.

Baseline (read before writing; never test without a baseline - test.md):
- ``backend/src/tollms/api/repository/internal.py:388-432``: request
  ``{user_id: UUID, org_ids: list[UUID] | None}``; ``X-Request-ID`` required
  (missing/blank -> 422); ``require_internal_auth`` gate; response
  ``{items: [{provider_id, provider_name, model_row_id, model_id, name,
  created_at}]}``.
- ``backend/src/tollms/api/repository/service.py:204-251``: non-empty
  ``org_ids`` -> ``Provider.org_id IN org_ids`` ONLY; otherwise personal
  (``Provider.org_id IS NULL AND Provider.user_id == user_id``); provider and
  model must both be ``is_deleted = false`` and ``is_active = true``; order
  ``(Provider.name, AIModel.model_id)``; ``created_at`` is unix seconds.

F1 (reviewer-required): the org scope must never leak the same user's personal
rows - and the personal scope must never leak org rows.

Rows are seeded directly on the suite ``db`` session (the style of
``tests/test_scope_isolation.py:165-193`` and
``tests/analytics_api/test_analytics_api.py:108-134``) so the liveness matrix
can flip ``is_active``/``is_deleted`` without the registry API's own filters
hiding the probe rows. Orgs come from the real org flow, as in
``tests/test_scope_isolation.py:47-50``.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from apps.platform_app.main import app as platform_app
from tollms.core.deps import get_db
from tollms.models.provider import Provider, ProviderType
from tollms.models.registered_model import AIModel, EndpointType

TEST_TOKEN = "model-list-pytest-token"


@pytest.fixture()
def pclient(db: Session, monkeypatch: pytest.MonkeyPatch):
    # Test-only service token (same pattern as
    # tests/s1_verify_workspace/test_model_entry_tail_fallback.py:27-40); the
    # no/wrong/unset-token 401/503 polarity is pinned below and in
    # tests/test_internal_auth_gates.py.
    monkeypatch.setenv("INTERNAL_SERVICE_TOKEN", TEST_TOKEN)

    def _override():
        yield db

    platform_app.dependency_overrides[get_db] = _override
    with TestClient(platform_app) as c:
        yield c
    platform_app.dependency_overrides.clear()


# --- helpers -----------------------------------------------------------------

def _post(
    pclient: TestClient,
    payload: dict,
    *,
    token: str | None = TEST_TOKEN,
    request_id: str | None = "ml-pytest",
):
    # Phase 4/5: gateway-allowed internal routes require exact identity.
    headers: dict[str, str] = {"X-Service-Name": "gateway"}
    if request_id is not None:
        headers["X-Request-ID"] = request_id
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    return pclient.post("/internal/v1/model-list", json=payload, headers=headers)


def _items(response) -> list[dict]:
    assert response.status_code == 200, response.text
    return response.json()["items"]


def _row_ids(response) -> list[str]:
    return [item["model_row_id"] for item in _items(response)]


def _provider(
    db: Session,
    *,
    user_id: uuid.UUID,
    org_id: uuid.UUID | None = None,
    name: str = "P",
    is_active: bool = True,
    is_deleted: bool = False,
) -> Provider:
    row = Provider(
        user_id=user_id,
        org_id=org_id,
        name=name,
        provider_type=ProviderType.CUSTOM,
        # Placeholder ciphertext: the listing path never decrypts credentials.
        credentials_encrypted="enc",
        is_active=is_active,
        is_deleted=is_deleted,
    )
    db.add(row)
    db.flush()
    return row


def _model(
    db: Session,
    provider: Provider,
    *,
    model_id: str = "m",
    name: str | None = None,
    is_active: bool = True,
    is_deleted: bool = False,
) -> AIModel:
    row = AIModel(
        provider_id=provider.id,
        model_id=model_id,
        name=name or model_id,
        endpoint_type=EndpointType.CHAT_COMPLETIONS,
        is_active=is_active,
        is_deleted=is_deleted,
    )
    db.add(row)
    db.flush()
    return row


def _org(client: TestClient, name: str) -> uuid.UUID:
    r = client.post("/api/v1/orgs", json={"name": name})
    assert r.status_code == 201, r.text
    return uuid.UUID(r.json()["id"])


# --- owner scope -------------------------------------------------------------

def test_personal_scope_only_owner_org_null_rows(
    pclient, db: Session, user_factory,
) -> None:
    owner = user_factory()
    other = user_factory(email=f"other-{uuid.uuid4().hex[:6]}@tollma.ai")
    uid, oid = uuid.UUID(owner["id"]), uuid.UUID(other["id"])

    own_p = _provider(db, user_id=uid, name="OwnP")
    own_m1 = _model(db, own_p, model_id="own-a")
    own_m2 = _model(db, own_p, model_id="own-b")
    other_p = _provider(db, user_id=oid, name="OtherP")
    other_m = _model(db, other_p, model_id="other-model")
    db.commit()

    r = _post(pclient, {"user_id": str(uid)})
    assert {item["model_row_id"] for item in _items(r)} == {str(own_m1.id), str(own_m2.id)}
    assert str(other_m.id) not in _row_ids(r)


def test_org_scope_excludes_personal_and_other_orgs(
    pclient, client: TestClient, db: Session, user_factory,
) -> None:
    """F1: org scope = exactly the named orgs, never the same user's personal
    rows (and the reverse for the personal scope)."""
    owner = user_factory()
    uid = uuid.UUID(owner["id"])
    org_a = _org(client, f"Model List A {uuid.uuid4().hex[:6]}")
    org_b = _org(client, f"Model List B {uuid.uuid4().hex[:6]}")
    stranger = user_factory(email=f"stranger-{uuid.uuid4().hex[:6]}@tollma.ai")

    personal_p = _provider(db, user_id=uid, name="PersonalP")
    personal_m = _model(db, personal_p, model_id="personal-model")
    org_a_p = _provider(db, user_id=uid, org_id=org_a, name="OrgAP")
    org_a_m = _model(db, org_a_p, model_id="org-a-model")
    org_b_p = _provider(db, user_id=uid, org_id=org_b, name="OrgBP")
    org_b_m = _model(db, org_b_p, model_id="org-b-model")
    # Org scope is decided by org_id alone: the creator user is audit, never
    # scope, so another user's org row is visible too.
    org_a_other_p = _provider(
        db, user_id=uuid.UUID(stranger["id"]), org_id=org_a, name="OrgAOtherP",
    )
    org_a_other_m = _model(db, org_a_other_p, model_id="org-a-other")
    db.commit()

    r = _post(pclient, {"user_id": str(uid), "org_ids": [str(org_a)]})
    assert set(_row_ids(r)) == {str(org_a_m.id), str(org_a_other_m.id)}
    assert str(personal_m.id) not in _row_ids(r)
    assert str(org_b_m.id) not in _row_ids(r)

    r = _post(pclient, {"user_id": str(uid)})
    assert _row_ids(r) == [str(personal_m.id)]


@pytest.mark.parametrize("org_ids", [None, []])
def test_empty_or_null_org_ids_behaves_as_personal(
    pclient, client: TestClient, db: Session, user_factory, org_ids,
) -> None:
    owner = user_factory()
    uid = uuid.UUID(owner["id"])
    personal_p = _provider(db, user_id=uid, name="PersonalP")
    personal_m = _model(db, personal_p, model_id="personal-model")
    org_p = _provider(
        db, user_id=uid, org_id=_org(client, f"Empty Org {uuid.uuid4().hex[:6]}"),
        name="OrgP",
    )
    org_m = _model(db, org_p, model_id="org-model")
    db.commit()

    r = _post(pclient, {"user_id": str(uid), "org_ids": org_ids})
    assert _row_ids(r) == [str(personal_m.id)]
    assert str(org_m.id) not in _row_ids(r)


# --- liveness ----------------------------------------------------------------

@pytest.mark.parametrize(
    ("provider_active", "provider_deleted", "model_active", "model_deleted"),
    [
        (False, False, True, False),   # inactive provider
        (True, True, True, False),     # soft-deleted provider
        (True, False, False, False),   # inactive model
        (True, False, True, True),     # soft-deleted model
    ],
)
def test_soft_deleted_and_inactive_rows_excluded(
    pclient, db: Session, user_factory,
    provider_active, provider_deleted, model_active, model_deleted,
) -> None:
    owner = user_factory()
    uid = uuid.UUID(owner["id"])
    live_p = _provider(db, user_id=uid, name="LiveP")
    live_m = _model(db, live_p, model_id="live")
    probe_p = _provider(
        db, user_id=uid, name="ProbeP",
        is_active=provider_active, is_deleted=provider_deleted,
    )
    _model(
        db, probe_p, model_id="probe",
        is_active=model_active, is_deleted=model_deleted,
    )
    # One dead dimension at a time: the live control must survive every case.
    db.commit()

    assert _row_ids(_post(pclient, {"user_id": str(uid)})) == [str(live_m.id)]


# --- ordering and shape ------------------------------------------------------

def test_ordering_by_provider_name_then_model_id(
    pclient, db: Session, user_factory,
) -> None:
    owner = user_factory()
    uid = uuid.UUID(owner["id"])
    zulu = _provider(db, user_id=uid, name="Zulu")
    _model(db, zulu, model_id="b-model")
    _model(db, zulu, model_id="a-model")
    alpha = _provider(db, user_id=uid, name="Alpha")
    _model(db, alpha, model_id="z-model")
    _model(db, alpha, model_id="a-model")
    db.commit()

    r = _post(pclient, {"user_id": str(uid)})
    assert [(item["provider_name"], item["model_id"]) for item in _items(r)] == [
        ("Alpha", "a-model"),
        ("Alpha", "z-model"),
        ("Zulu", "a-model"),
        ("Zulu", "b-model"),
    ]


def test_response_shape_exact_keys_uuid_strings_and_unix_seconds(
    pclient, db: Session, user_factory,
) -> None:
    owner = user_factory()
    uid = uuid.UUID(owner["id"])
    provider = _provider(db, user_id=uid, name="ShapeP")
    model = _model(db, provider, model_id="shape-model", name="Shape Model")
    db.commit()
    db.refresh(model)

    r = _post(pclient, {"user_id": str(uid)})
    body = r.json()
    assert set(body) == {"items"}
    assert len(body["items"]) == 1
    item = body["items"][0]
    assert set(item) == {
        "provider_id", "provider_name", "model_row_id", "model_id", "name",
        "created_at",
    }
    assert item["provider_id"] == str(provider.id)
    assert item["provider_name"] == "ShapeP"
    assert item["model_row_id"] == str(model.id)
    assert item["model_id"] == "shape-model"
    assert item["name"] == "Shape Model"
    # Integer unix seconds, the unit /v1/models renders and rust CatalogModel parses.
    assert type(item["created_at"]) is int
    assert item["created_at"] == int(model.created_at.timestamp())


# --- validation and auth gates ----------------------------------------------

@pytest.mark.parametrize(
    ("payload", "request_id"),
    [
        ({"org_ids": [str(uuid.uuid4())]}, "ml-422"),               # user_id missing
        ({"user_id": "not-a-uuid"}, "ml-422"),                       # malformed user_id
        ({"user_id": str(uuid.uuid4()), "org_ids": ["not-a-uuid"]}, "ml-422"),  # malformed org id
        ({"user_id": str(uuid.uuid4())}, None),                      # X-Request-ID missing
        ({"user_id": str(uuid.uuid4())}, "   "),                     # X-Request-ID blank
    ],
)
def test_validation_422_matrix(pclient, payload: dict, request_id) -> None:
    r = _post(pclient, payload, request_id=request_id)
    assert r.status_code == 422, (r.status_code, r.text)


def test_auth_missing_and_invalid_token_401(
    pclient, monkeypatch: pytest.MonkeyPatch,
) -> None:
    payload = {"user_id": str(uuid.uuid4())}
    r = _post(pclient, payload, token=None)
    assert r.status_code == 401, (r.status_code, r.text)
    r = _post(pclient, payload, token="wrong-token-value")
    assert r.status_code == 401, (r.status_code, r.text)


def test_auth_unconfigured_service_token_503(
    pclient, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unset server token fails closed (503), never open."""
    monkeypatch.delenv("INTERNAL_SERVICE_TOKEN", raising=False)
    r = _post(pclient, {"user_id": str(uuid.uuid4())})
    assert r.status_code == 503, (r.status_code, r.text)
